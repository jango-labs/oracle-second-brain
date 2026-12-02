from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import review
from ..auth import require
from ..db import queue
from ..db.connection import connect
from ..ingest import pipeline
from ..sources import ForbiddenSource, SourceRepository

router = APIRouter(prefix="/v1")
admin = Depends(require("admin"))
reader = Depends(require("read"))
capture = Depends(require("capture"))


def db(request: Request):
    conn = connect(request.app.state.settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


def repo_for(request: Request, conn) -> SourceRepository:
    return SourceRepository(request.app.state.settings, conn)


class TextCapture(BaseModel):
    text: str
    title: str | None = None
    url: str | None = None
    user_context: str | None = None
    channel: str = "api"


class UrlCapture(BaseModel):
    url: str
    user_context: str | None = None
    kind: str = "auto"          # auto | video
    channel: str = "api"


def _result(r) -> dict:
    return {"source_id": r.source_id, "duplicate": r.duplicate, "job_id": r.job_id, "state": r.state}


@router.post("/capture/file", dependencies=[capture])
async def capture_file(request: Request, file: UploadFile = File(...), title: str | None = Form(None),
                       user_context: str | None = Form(None), original_location: str | None = Form(None),
                       channel: str = Form("api"), conn=Depends(db)):
    s = request.app.state.settings
    limit = s.api.max_upload_mb * 1024 * 1024
    s.temp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=s.temp_dir, delete=False) as tmp:
        size = 0
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > limit:
                Path(tmp.name).unlink(missing_ok=True)
                raise HTTPException(413, f"upload exceeds {s.api.max_upload_mb} MB")
            tmp.write(chunk)
    try:
        if size == 0:
            raise HTTPException(400, "empty upload")
        try:
            res = repo_for(request, conn).capture_file(Path(tmp.name), title=title, user_context=user_context,
                                                       original_location=original_location, channel=channel,
                                                       filename=file.filename or "upload")
        except ForbiddenSource as e:
            raise HTTPException(415, str(e))
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return _result(res)


@router.post("/capture/text", dependencies=[capture])
def capture_text(body: TextCapture, request: Request, conn=Depends(db)):
    if not body.text.strip():
        raise HTTPException(400, "text is empty")
    return _result(repo_for(request, conn).capture_text(body.text, title=body.title, original_location=body.url,
                                                        user_context=body.user_context, channel=body.channel))


@router.post("/capture/url", dependencies=[capture])
def capture_url(body: UrlCapture, conn=Depends(db)):
    if not body.url.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "url must be http(s)")
    jid = queue.enqueue(conn, "web.capture", {"url": body.url, "user_context": body.user_context,
                                              "kind": body.kind, "channel": body.channel}, max_attempts=3)
    return {"queued": True, "job_id": jid, "url": body.url}


_URL_ONLY = re.compile(r"^\s*(https?://\S+)\s*$", re.I)
_URL_IN = re.compile(r"https?://[^\s<>\"']+", re.I)


@router.post("/capture/share", dependencies=[capture])
async def capture_share(request: Request, file: UploadFile | None = File(None), url: str | None = Form(None), text: str | None = Form(None),
                        title: str | None = Form(None), user_context: str | None = Form(None), channel: str = Form("shortcut"), conn=Depends(db)):
    """One endpoint for the iOS/iPadOS Share Sheet: whatever was shared (a link, selected text, an image, a PDF) goes in, the Brain decides.
    - a file whose entire content is a single URL (what Shortcuts sends for a shared link) becomes a web capture
    - text that is only a URL, or a title followed by a URL (Safari/News share), becomes a web capture
    - other text becomes a note; other files are preserved as originals"""
    s = request.app.state.settings
    why = (user_context or "").strip() or None
    repo = repo_for(request, conn)

    def queue_url(u: str, t: str | None):
        jid = queue.enqueue(conn, "web.capture", {"url": u, "user_context": why, "kind": "auto", "channel": channel}, max_attempts=3)
        return {"kind": "url", "queued": True, "job_id": jid, "url": u}

    # Precedence: a real file (image/PDF/document) wins. If the "file" is just text/HTML that accompanies a URL (Shortcuts can turn a shared
    # link into its downloaded page), the URL wins so the Brain makes its own clean snapshot.
    page_like = file is not None and (file.filename or "").lower().endswith((".html", ".htm", ".txt", "")) and not (file.content_type or "").startswith(("image/", "application/pdf"))
    # A link counts only when the shared thing IS a link. Free text that merely CONTAINS links (an email with a footer privacy-policy URL) is content,
    # never a reason to go fetch some other page.
    link = _URL_ONLY.match(url or "") or _URL_ONLY.match(text or "")
    if not link and url and url.strip() and not (text and text.strip()) and file is None:
        link = _URL_IN.search(url)                       # a bare `url` parameter on its own may carry surrounding words
        if link is None:
            raise HTTPException(400, "url must be http(s)")
    if link and (file is None or page_like):
        return queue_url(link.group(1) if link.re is _URL_ONLY else link.group(0), title)
    if file is not None:
        data = await file.read()
        if not data:
            raise HTTPException(400, "empty upload")
        if len(data) > s.api.max_upload_mb * 1024 * 1024:
            raise HTTPException(413, f"upload exceeds {s.api.max_upload_mb} MB")
        if len(data) < 4096:
            m = _URL_ONLY.match(data.decode("utf-8", errors="ignore"))
            if m:
                return queue_url(m.group(1), title)
        s.temp_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=s.temp_dir, delete=False) as tmp:
            tmp.write(data)
        try:
            try:
                res = repo.capture_file(Path(tmp.name), title=title, user_context=why, channel=channel, filename=file.filename or "shared-item")
            except ForbiddenSource as e:
                raise HTTPException(415, str(e))
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return {"kind": "file", **_result(res)}
    if text and text.strip():
        m = _URL_ONLY.match(text)
        if m:
            return queue_url(m.group(1), title)
        found = _URL_IN.findall(text)
        rest = _URL_IN.sub("", text).strip()
        last = text.strip().splitlines()[-1].strip()
        if len(found) == 1 and len(rest) < 200 and "\n" not in rest and _URL_ONLY.match(last):      # "Article title <newline> https://..." from Safari/News
            return queue_url(found[0], title or rest or None)
        return {"kind": "text", **_result(repo.capture_text(text, title=title, user_context=why, channel=channel))}
    raise HTTPException(400, "nothing to capture: send a file, url or text")


@router.get("/sources", dependencies=[reader])
def list_sources(state: str | None = None, type: str | None = None, q: str | None = None, limit: int = 100,
                 conn=Depends(db)):
    sql, args = "SELECT * FROM sources WHERE 1=1", []
    if state:
        sql += " AND processing_state=?"
        args.append(state)
    if type:
        sql += " AND source_type=?"
        args.append(type)
    if q:
        sql += " AND (title LIKE ? OR original_location LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    rows = conn.execute(sql + " ORDER BY captured_at DESC LIMIT ?", (*args, min(limit, 500))).fetchall()
    return [dict(r) for r in rows]


@router.get("/sources/{source_id}", dependencies=[reader])
def get_source(source_id: str, request: Request, conn=Depends(db)):
    repo = repo_for(request, conn)
    row = repo.get(source_id)
    if row is None:
        raise HTTPException(404, "unknown source")
    events = [dict(r) for r in conn.execute("SELECT * FROM capture_events WHERE source_id=? ORDER BY id", (source_id,))]
    return {"source": dict(row), "stages": pipeline.stages_for(conn, source_id), "capture_events": events,
            "view_original": f"/v1/sources/{source_id}/original"}


@router.get("/sources/{source_id}/original", dependencies=[reader])
def view_original(source_id: str, request: Request, conn=Depends(db)):
    repo = repo_for(request, conn)
    row = repo.get(source_id)
    if row is None:
        raise HTTPException(404, "unknown source")
    p = repo.original_path(source_id)
    if not p.exists():
        raise HTTPException(410, "original is missing from the repository")
    return FileResponse(p, filename=row["filename"], media_type=row["mime_type"] or "application/octet-stream",
                        content_disposition_type="inline")


@router.get("/sources/{source_id}/document", dependencies=[reader])
def source_document(source_id: str, request: Request):
    doc = pipeline.load_normalized(request.app.state.settings, source_id)
    if doc is None:
        raise HTTPException(404, "no normalized document (not processed yet?)")
    return json.loads(doc.model_dump_json())


@router.post("/sources/{source_id}/retry", dependencies=[admin])
def retry_source(source_id: str, request: Request, conn=Depends(db)):
    if repo_for(request, conn).get(source_id) is None:
        raise HTTPException(404, "unknown source")
    return {"job_id": pipeline.requeue(conn, source_id)}


@router.get("/review", dependencies=[reader])
def list_review(request: Request, status: str | None = "open", kind: str | None = None, conn=Depends(db)):
    items = review.list_items(conn, status or None, kind)
    open_res = [i for i in items if i["kind"] == "entity_resolution" and i.get("status") == "open"]
    if open_res:
        # candidates were computed when the item was queued; notes created since (e.g. "United Airlines") must be offered too
        from ..knowledge.vault import Vault
        from ..processor.resolve import EntityIndex

        objs = Vault(request.app.state.settings.vault_dir).scan()[0]
        idx = EntityIndex(objs)
        for i in open_res:
            p = i["payload"]
            m = p["mention"]
            fresh = idx.resolve(m["name"], m["type"], m.get("aliases")).candidates
            seen = {c["id"] for c in fresh}
            p["candidates"] = [c for c in fresh if c["id"] in objs] + [c for c in p["candidates"] if c["id"] in objs and c["id"] not in seen]
    return items


@router.get("/jobs", dependencies=[reader])
def list_jobs(status: str | None = None, limit: int = 50, conn=Depends(db)):
    sql, args = "SELECT id,type,status,attempts,max_attempts,created_at,finished_at,last_error FROM jobs", []
    if status:
        sql += " WHERE status=?"
        args.append(status)
    return [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, min(limit, 500)))]
