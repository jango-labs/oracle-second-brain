from __future__ import annotations

import json
from datetime import date

from fastapi import File, UploadFile, APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import review
from ..ai.provider import get_provider
from ..auth import require
from ..brain.conversations import ConversationStore
from ..brain.service import BrainService, NotFound
from ..db import queue
from ..processor import apply
from .routes_sources import db

router = APIRouter(prefix="/v1")
admin = Depends(require("admin"))
reader = Depends(require("read"))


def svc(request: Request, conn=Depends(db)) -> BrainService:
    s = request.app.state.settings
    try:
        provider = get_provider(s)
    except Exception:  # noqa: BLE001 - provider optional for read endpoints
        provider = None
    return BrainService(s, conn, provider, getattr(request.app.state, "connectors", None))


def convs(request: Request) -> ConversationStore:
    if not hasattr(request.app.state, "conv_store"):
        request.app.state.conv_store = ConversationStore(request.app.state.settings)
    return request.app.state.conv_store


def nf(e: NotFound):
    raise HTTPException(404, str(e.args[0]) if e.args else "not found")


class SearchBody(BaseModel):
    query: str
    scopes: list[str] = ["brain"]
    k: int = 8
    object_types: list[str] | None = None
    as_of: date | None = None
    include_history: bool | None = None


class AskBody(BaseModel):
    question: str
    scopes: list[str] = ["brain"]
    conversation_id: str | None = None
    temporary: bool = False
    agent: str | None = None                  # "auto" routes to a specialist; an agent id forces one; None = general Jango
    protected: list[str] | None = None        # explicit opt-in: categories of the encrypted Protected repository to include


class DecideBody(BaseModel):
    action: str
    merge_into: str | None = None
    effective_from: str | None = None
    note: str | None = None
    entity: dict | None = None
    category: str | None = None


@router.post("/search", dependencies=[reader])
def search(b: SearchBody, brain: BrainService = Depends(svc)):
    return brain.search(b.query, b.scopes, b.k, b.object_types, b.as_of, b.include_history)


@router.post("/ask")
def ask(b: AskBody, request: Request, scope: str = Depends(require("read")), brain: BrainService = Depends(svc),
        store: ConversationStore = Depends(convs)):
    """Server-sent events: conversation | evidence | token* | done. Temporary chats are never stored or processed.
    A read-scope token (MCP) can only ask in temporary mode."""
    cid, history = None, []
    if scope == "read":
        b.temporary = True
        if b.protected:
            raise HTTPException(403, "protected knowledge is not available to this token")
    if b.protected:
        b.temporary = True                    # protected Q&A is never stored, promoted or learned from
    if not b.temporary:
        if b.conversation_id:
            c = store.get(b.conversation_id)
            if c is None:
                raise HTTPException(404, "unknown conversation")
            cid, history = b.conversation_id, [{"role": m["role"], "content": m["content"]} for m in c["messages"]]
        else:
            cid = store.create(b.question[:60])
        store.add(cid, "user", b.question)

    def gen():
        if cid:
            yield f"data: {json.dumps({'type': 'conversation', 'id': cid})}\n\n"
        evidence: list = []
        extra = None
        if b.protected:
            from ..protected.store import ProtectedLocked, ProtectedStore
            from ..search.retrieve import EvidenceItem, SourceRef

            if brain.provider is None or brain.provider.name not in ("local", "fake"):
                yield f"data: {json.dumps({'type': 'error', 'message': 'Protected content can only be answered by a local model.'})}\n\n"
                return
            try:
                hits = ProtectedStore(request.app.state.settings, request.app.state.secrets, brain.provider).search(b.question, b.protected or None, 4)
            except ProtectedLocked as e:
                yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
                return
            extra = [EvidenceItem(id="", kind="protected", scope="protected", title=f"{h['category']}: {h['title']}", text=h["text"],
                                  sources=[SourceRef(source_id=h["record"], title=h["title"], locator=h["locator"])], signals={"protected": True})
                     for h in hits]
        stream = brain.asker.ask_stream(b.question, b.scopes, history=history, extra_evidence=extra)
        if b.agent and not b.protected:
            from ..agents.registry import load_profiles, route
            from ..agents.runner import AgentRunner

            profiles = load_profiles(request.app.state.settings)
            aid = route(b.question, profiles)[0] if b.agent == "auto" else b.agent
            if aid in profiles and brain.provider is not None:
                stream = AgentRunner(brain).ask_stream(profiles[aid], b.question, None, history=history)
                yield f"data: {json.dumps({'type': 'agent', 'id': aid, 'name': profiles[aid].name})}\n\n"
        for ev in stream:
            if ev["type"] == "evidence":
                evidence = ev["evidence"]
            if ev["type"] == "done" and cid:
                store.add(cid, "assistant", ev["answer"], evidence, {"citations": ev["citations"], "confidence": ev["confidence"], "found": ev["found"]})
            yield f"data: {json.dumps(ev, default=str)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/conversations", dependencies=[admin])
def list_conversations(store: ConversationStore = Depends(convs)):
    return store.list()


@router.get("/conversations/{cid}", dependencies=[admin])
def get_conversation(cid: str, store: ConversationStore = Depends(convs)):
    c = store.get(cid)
    if c is None:
        raise HTTPException(404, "unknown conversation")
    return c


@router.delete("/conversations/{cid}", dependencies=[admin])
def delete_conversation(cid: str, store: ConversationStore = Depends(convs)):
    store.delete(cid)
    return {"deleted": cid}


@router.post("/conversations/{cid}/promote", dependencies=[admin])
def promote(cid: str, conn=Depends(db), store: ConversationStore = Depends(convs)):
    if store.get(cid) is None:
        raise HTTPException(404, "unknown conversation")
    return {"job_id": queue.enqueue(conn, "conversation.promote", {"conversation_id": cid})}


@router.get("/entities/{ref}", dependencies=[reader])
def entity(ref: str, include_history: bool = True, brain: BrainService = Depends(svc)):
    try:
        return brain.get_entity(ref, include_history)
    except NotFound as e:
        nf(e)


@router.get("/entities/{ref}/relationships", dependencies=[reader])
def relationships(ref: str, depth: int = 1, brain: BrainService = Depends(svc)):
    try:
        return brain.get_relationships(ref, depth)
    except NotFound as e:
        nf(e)


@router.get("/entities/{ref}/sources", dependencies=[reader])
def entity_sources(ref: str, brain: BrainService = Depends(svc)):
    try:
        return brain.get_sources(ref)
    except NotFound as e:
        nf(e)


@router.get("/read/{source_id}", dependencies=[reader])
def read_source(source_id: str, locator: str | None = None, max_chars: int = 6000, brain: BrainService = Depends(svc)):
    try:
        return brain.read_source(source_id, locator, min(max_chars, 40000))
    except NotFound as e:
        nf(e)


@router.get("/projects", dependencies=[reader])
def projects(status: str | None = None, brain: BrainService = Depends(svc)):
    return brain.list_projects(status)


@router.get("/projects/{ref}", dependencies=[reader])
def project(ref: str, brain: BrainService = Depends(svc)):
    try:
        return brain.get_project(ref)
    except NotFound as e:
        nf(e)


@router.get("/timeline", dependencies=[reader])
def timeline(start: date | None = None, end: date | None = None, kind: str | None = None, limit: int = 200,
             brain: BrainService = Depends(svc)):
    return brain.get_timeline(start, end, kind.split(",") if kind else None, min(limit, 500))


@router.get("/dashboard", dependencies=[reader])
def dashboard(brain: BrainService = Depends(svc), conn=Depends(db)):
    h = brain.health(check_services=False)
    return {"upcoming": brain.upcoming(), "projects": brain.list_projects("active"), "recent_knowledge": brain.recent_knowledge(),
            "recent_captures": brain.recent_captures(), "needs_review": h["review"], "confirm_trips": brain.trips_to_confirm(), "renewals": brain.warranties_due(), "health": {"status": h["status"], "issues": h["issues"][:5]},
            "today": brain.connectors.today() if brain.connectors else {"events": [], "available": False}}


class TripOutcome(BaseModel):
    outcome: str          # completed | cancelled


@router.post("/trips/{ref}/outcome", dependencies=[admin])
def trip_outcome(ref: str, b: TripOutcome, request: Request, brain: BrainService = Depends(svc), conn=Depends(db)):
    from ..brain.actions import ActionError, set_trip_outcome

    try:
        obj = brain._object(ref)
        out = set_trip_outcome(request.app.state.settings, obj.id, b.outcome)
    except NotFound as e:
        nf(e)
    except ActionError as e:
        raise HTTPException(400, str(e))
    queue.enqueue(conn, "index.sync", {})            # so answers reflect the confirmation within seconds
    return out


class WarrantyOutcome(BaseModel):
    outcome: str          # renewed | declined | snooze


@router.post("/warranties/{ref}/outcome", dependencies=[admin])
def warranty_outcome(ref: str, b: WarrantyOutcome, request: Request, brain: BrainService = Depends(svc), conn=Depends(db)):
    from ..brain.actions import ActionError, set_warranty_outcome

    try:
        obj = brain._object(ref)
        out = set_warranty_outcome(request.app.state.settings, obj.id, b.outcome)
    except NotFound as e:
        nf(e)
    except ActionError as e:
        raise HTTPException(400, str(e))
    queue.enqueue(conn, "index.sync", {})
    return out


@router.get("/media/{ref}", dependencies=[reader])
def media(ref: str, brain: BrainService = Depends(svc)):
    from fastapi.responses import FileResponse

    p = brain.media_path(ref)
    if p is None:
        raise HTTPException(404, "no image")
    return FileResponse(p, media_type=brain.IMAGE_EXT[p.suffix.lower()], headers={"Cache-Control": "private, max-age=86400"})


@router.post("/media/{ref}", dependencies=[admin])
async def upload_media(ref: str, request: Request, file: UploadFile = File(...), brain: BrainService = Depends(svc), conn=Depends(db)):
    from ..brain.actions import ActionError, set_picture

    try:
        obj = brain._object(ref)
        out = set_picture(request.app.state.settings, obj.id, await file.read(), file.filename or "")
    except NotFound as e:
        nf(e)
    except ActionError as e:
        raise HTTPException(400, str(e))
    queue.enqueue(conn, "index.sync", {})
    return out


@router.get("/collection", dependencies=[reader])
def collection(type: str = "album", q: str | None = None, limit: int = 500, device: str | None = None, brain: BrainService = Depends(svc)):
    rows = brain.collection(type, q, 5000)
    if device:                                           # only the records whose primary playback device is this one
        ids = {x.id for x in brain._audio_objs()[2].get(device, [])}
        rows = [r for r in rows if r["id"] in ids]
    return rows[: min(limit, 1000)]


@router.get("/audio", dependencies=[reader])
def audio_list(status: str | None = None, q: str | None = None, brain: BrainService = Depends(svc)):
    return brain.audio_list(status, q)


@router.get("/audio/system", dependencies=[reader])
def audio_system(brain: BrainService = Depends(svc)):
    return brain.audio_system()


@router.get("/audio/{ref}", dependencies=[reader])
def audio_detail(ref: str, brain: BrainService = Depends(svc)):
    try:
        return brain.audio_detail(ref)
    except NotFound as e:
        nf(e)


@router.get("/brain-health", dependencies=[reader])
def brain_health(brain: BrainService = Depends(svc)):
    return brain.health()


@router.post("/review/{item_id}/decide", dependencies=[admin])
def decide(item_id: int, b: DecideBody, request: Request, conn=Depends(db)):
    try:
        return apply.decide(request.app.state.settings, conn, item_id,
                            {**b.model_dump(exclude_none=True), "_secrets": request.app.state.secrets})
    except apply.DecisionError as e:
        raise HTTPException(400, str(e))


@router.post("/index/sync", dependencies=[admin])
def index_sync(conn=Depends(db)):
    return {"job_id": queue.enqueue(conn, "index.sync", {})}


@router.get("/index/status", dependencies=[reader])
def index_status(brain: BrainService = Depends(svc)):
    return brain.store.stats()
