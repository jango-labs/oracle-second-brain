from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..auth import require
from ..sources import SourceRepository
from .routes_sources import db

router = APIRouter(prefix="/v1")
admin = Depends(require("admin"))
reader = Depends(require("read"))


def hub(request: Request):
    h = getattr(request.app.state, "connectors", None)
    if h is None:
        raise HTTPException(503, "connectors are not initialised")
    return h


class EmailCapture(BaseModel):
    account: str
    uid: str
    mailbox: str | None = None
    user_context: str | None = None
    include_attachments: bool = True


class EventCapture(BaseModel):
    calendar: str
    uid: str
    user_context: str | None = None


@router.get("/connectors/status", dependencies=[reader])
def connectors_status(h=Depends(hub)):
    return h.status()


@router.get("/email/search", dependencies=[reader])
def email_search(q: str, account: str | None = None, limit: int = 10, h=Depends(hub)):
    msgs, notes = h.search_email(q, [account] if account else None, min(limit, 25))
    return {"results": [m.model_dump(mode="json") for m in msgs], "notes": notes, "mode": "read-only"}


@router.get("/email/{account}/{uid}", dependencies=[reader])
def email_read(account: str, uid: str, mailbox: str | None = None, h=Depends(hub)):
    try:
        m = h.get_email(account, uid, mailbox)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0]))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"mail provider error: {type(e).__name__}")
    d = m.model_dump(mode="json", exclude={"raw"})
    d["body"] = d["body"][:20000]
    return d


@router.post("/email/capture", dependencies=[admin])
def email_capture(b: EmailCapture, request: Request, h=Depends(hub), conn=Depends(db)):
    try:
        return h.capture_email(SourceRepository(request.app.state.settings, conn), b.account, b.uid, b.user_context, b.mailbox, b.include_attachments)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0]))


@router.get("/calendar/today", dependencies=[reader])
def calendar_today(h=Depends(hub)):
    return h.today()


@router.get("/calendar/upcoming", dependencies=[reader])
def calendar_upcoming(days: int = 7, h=Depends(hub)):
    return h.upcoming(min(days, 90))


@router.post("/calendar/capture", dependencies=[admin])
def calendar_capture(b: EventCapture, request: Request, h=Depends(hub), conn=Depends(db)):
    now = datetime.now().astimezone()
    evs, _ = h.events(now - timedelta(days=365), now + timedelta(days=365))
    ev = next((e for e in evs if e.uid == b.uid and e.calendar == b.calendar), None)
    if ev is None:
        raise HTTPException(404, "event not found in the next/previous 12 months")
    return h.capture_event(SourceRepository(request.app.state.settings, conn), ev, b.user_context)


@router.get("/photos/search", dependencies=[reader])
def photos_search(q: str, limit: int = 10, h=Depends(hub)):
    return h.search_photos(q, min(limit, 50))
