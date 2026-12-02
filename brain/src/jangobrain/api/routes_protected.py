"""Protected knowledge endpoints. Admin scope ONLY: read/capture tokens (MCP, mobile Shortcut) can never reach protected data."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from ..ai.provider import get_provider
from ..auth import require
from ..ingest.extractors import extract
from ..ingest.models import ExtractionError, UnsupportedFormat
from ..protected.store import CATEGORIES, ProtectedLocked, ProtectedStore

router = APIRouter(prefix="/v1/protected")
admin = Depends(require("admin"))


def local_provider_or_none(request: Request):
    try:
        p = get_provider(request.app.state.settings)
    except Exception:  # noqa: BLE001
        return None
    return p if p.name in ("local", "fake") else None      # protected text is only ever embedded by a LOCAL model


def pstore(request: Request) -> ProtectedStore:
    return ProtectedStore(request.app.state.settings, request.app.state.secrets, local_provider_or_none(request))


class SearchBody(BaseModel):
    query: str
    categories: list[str] | None = None
    k: int = 5


@router.get("/status", dependencies=[admin])
def status(store: ProtectedStore = Depends(pstore)):
    return {"key_present": store.has_key(), "categories": list(CATEGORIES)}


@router.post("/search", dependencies=[admin])
def search(b: SearchBody, store: ProtectedStore = Depends(pstore)):
    try:
        return {"results": store.search(b.query, b.categories, min(b.k, 20)), "notice": "protected content: local model only"}
    except ProtectedLocked as e:
        raise HTTPException(423, str(e))


@router.post("/add", dependencies=[admin])
async def add(request: Request, category: str = Form(...), title: str = Form(...), file: UploadFile = File(...), store: ProtectedStore = Depends(pstore)):
    if category not in CATEGORIES:
        raise HTTPException(400, f"category must be one of {CATEGORIES}")
    s = request.app.state.settings
    with tempfile.NamedTemporaryFile(dir=s.temp_dir, suffix=Path(file.filename or "x").suffix, delete=False) as tmp:
        tmp.write(await file.read())
    p = Path(tmp.name)
    try:
        try:
            doc = extract(p, s)
        except (UnsupportedFormat, ExtractionError) as e:
            raise HTTPException(422, str(e))
        text = "\n\n".join(sg.text for sg in doc.segments)
        return store.add(category, title, text, original=p, locators=[sg.locator for sg in doc.segments])
    except ProtectedLocked as e:
        raise HTTPException(423, str(e))
    finally:
        p.unlink(missing_ok=True)
