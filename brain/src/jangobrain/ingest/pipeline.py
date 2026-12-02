"""Ingestion pipeline: ordered, observable stages. Later phases register more stages (classify, entities, embed, ...)."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .. import review
from ..config import Settings
from ..db.migrations import utcnow
from ..sources import SourceRepository
from ..worker.handlers import JobContext, NoRetry
from .extractors import extract
from .models import ExtractionError, NormalizedDocument, StoredOnly, UnsupportedFormat

log = logging.getLogger("jangobrain.ingest")


@dataclass
class PipelineContext:
    jctx: JobContext
    repo: SourceRepository
    source: dict
    path: Path
    doc: NormalizedDocument | None = None
    notes: dict = field(default_factory=dict)

    @property
    def settings(self) -> Settings:
        return self.jctx.settings

    @property
    def conn(self) -> sqlite3.Connection:
        return self.jctx.conn


StageFn = Callable[[PipelineContext], dict | None]
STAGES: list[tuple[int, str, StageFn]] = []


def register_stage(name: str, order: int, fn: StageFn) -> None:
    STAGES[:] = [s for s in STAGES if s[1] != name]
    STAGES.append((order, name, fn))
    STAGES.sort(key=lambda s: s[0])


def normalized_path(settings: Settings, source_id: str) -> Path:
    return settings.data_dir / "normalized" / f"{source_id}.json"


def load_normalized(settings: Settings, source_id: str) -> NormalizedDocument | None:
    p = normalized_path(settings, source_id)
    return NormalizedDocument.model_validate_json(p.read_text()) if p.exists() else None


# ---------------- built-in stages ----------------
def stage_identify(pc: PipelineContext) -> dict:
    from ..sources import sha256_file

    if not pc.path.exists():
        raise NoRetry(f"original missing from repository: {pc.source['repo_path']}")
    if sha256_file(pc.path) != pc.source["content_sha256"]:
        raise NoRetry("original no longer matches its recorded hash (repository integrity problem)")
    return {"extension": pc.path.suffix.lower(), "mime": pc.source.get("mime_type"), "size": pc.source["size_bytes"]}


def stage_extract(pc: PipelineContext) -> dict:
    try:
        pc.doc = extract(pc.path, pc.settings)
    except UnsupportedFormat as e:
        raise NoRetry(f"unsupported: {e}") from e
    except ExtractionError as e:
        raise NoRetry(f"extraction failed: {e}") from e
    return {"extractor": pc.doc.extractor, "segments": len(pc.doc.segments), "ocr_used": pc.doc.ocr_used,
            "warnings": pc.doc.warnings}


def stage_normalize(pc: PipelineContext) -> dict:
    doc = pc.doc
    assert doc is not None
    seen, kept = set(), []
    for seg in doc.segments:
        seg.text = "\n".join(" ".join(line.split()) for line in seg.text.replace("\r", "").splitlines()).strip()
        key = (seg.locator, seg.text)
        if seg.text and key not in seen:
            seen.add(key)
            kept.append(seg)
    doc.segments = kept
    for i, seg in enumerate(doc.segments, 1):
        seg.id = f"s{i:04d}"
    doc.source_id = pc.source["source_id"]
    doc.source_type = pc.source["source_type"]
    doc.url = doc.url or pc.source["original_location"]
    if pc.source["title"] and (not doc.title or doc.title == Path(pc.source["filename"] or "").stem):
        doc.title = pc.source["title"]
    p = normalized_path(pc.settings, doc.source_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(doc.model_dump_json(indent=1))
    os.replace(tmp, p)
    return {"segments": len(doc.segments), "characters": doc.char_count(), "path": str(p.relative_to(pc.settings.root))}


def stage_sensitivity(pc: PipelineContext) -> dict:
    """Detect highly sensitive identifiers. Such sources are NOT mined for knowledge and NOT added to the normal search index;
    the user is asked whether to move them to the encrypted Protected repository."""
    from ..protected.minimize import contains_sensitive

    text = pc.doc.full_text() if pc.doc else ""
    kinds = contains_sensitive(text)
    if not kinds:
        pc.conn.execute("UPDATE sources SET sensitive=0 WHERE source_id=?", (pc.source["source_id"],))      # a re-check may clear an old flag
        review.resolve_for_source(pc.conn, pc.source["source_id"], ("sensitive_content",), "no longer detected as sensitive")
        return {"sensitive": False}
    pc.conn.execute("UPDATE sources SET sensitive=1 WHERE source_id=?", (pc.source["source_id"],))
    pc.notes["sensitive"] = kinds
    review.create_item(pc.conn, "sensitive_content", pc.source["title"],
                       f"Looks like it contains: {', '.join(kinds)}. It was not analysed or added to search. Move it to Protected (encrypted)?",
                       source_id=pc.source["source_id"], payload={"kinds": kinds, "categories": ["health", "finance", "insurance", "tax", "legal", "identity"]})
    return {"sensitive": True, "kinds": kinds}


register_stage("identify", 10, stage_identify)
register_stage("extract", 20, stage_extract)
register_stage("normalize", 30, stage_normalize)
register_stage("sensitivity", 35, stage_sensitivity)


# ---------------- runner ----------------
def _stage_row(conn, sid, stage, status, detail=None, error=None):
    if status == "running":
        conn.execute("INSERT INTO source_stages (source_id, stage, status, started_at) VALUES (?,?, 'running', ?) "
                     "ON CONFLICT(source_id, stage) DO UPDATE SET status='running', started_at=excluded.started_at, "
                     "finished_at=NULL, detail_json=NULL, error=NULL", (sid, stage, utcnow()))
    else:
        conn.execute("UPDATE source_stages SET status=?, finished_at=?, detail_json=?, error=? WHERE source_id=? AND stage=?",
                     (status, utcnow(), json.dumps(detail or {}), error, sid, stage))


def stages_for(conn: sqlite3.Connection, source_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM source_stages WHERE source_id=? ORDER BY started_at", (source_id,))]


def process_source(jctx: JobContext, source_id: str, force: bool = False) -> dict:
    repo = SourceRepository(jctx.settings, jctx.conn)
    row = repo.get(source_id)
    if row is None:
        raise NoRetry(f"unknown source {source_id}")
    source = dict(row)
    if source["processing_state"] == "processed" and not force:
        return {"status": "already_processed"}
    repo.set_state(source_id, "processing")
    pc = PipelineContext(jctx, repo, source, repo.original_path(source_id))
    results = {}
    for _, name, fn in STAGES:
        _stage_row(jctx.conn, source_id, name, "running")
        try:
            detail = fn(pc) or {}
        except StoredOnly as e:        # preserved, nothing to extract: a visible, non-failure end state
            _stage_row(jctx.conn, source_id, name, "succeeded", {"stored_only": str(e)})
            repo.set_state(source_id, "stored")
            return {"status": "stored", "reason": str(e)}
        except Exception as e:  # noqa: BLE001 - recorded, then re-raised for retry / review
            _stage_row(jctx.conn, source_id, name, "failed", error=f"{type(e).__name__}: {e}")
            state = "unsupported" if isinstance(e, NoRetry) and str(e).startswith("unsupported") else "failed"
            repo.set_state(source_id, state, f"{name}: {type(e).__name__}: {e}")
            log.error("ingest stage failed", extra={"source_id": source_id, "stage": name, "error_type": type(e).__name__})
            if isinstance(e, NoRetry):
                _file_review(jctx.conn, source, name, str(e), state)
            raise
        _stage_row(jctx.conn, source_id, name, "succeeded", detail)
        results[name] = detail
    repo.set_state(source_id, "processed")
    review.resolve_for_source(jctx.conn, source_id, ("ingest_failed", "unsupported_format"), "processed successfully")
    log.info("source processed", extra={"source_id": source_id, "stages": list(results)})
    return {"status": "processed", "stages": results}


def _file_review(conn, source: dict, stage: str, error: str, state: str) -> None:
    kind = "unsupported_format" if state == "unsupported" else "ingest_failed"
    review.create_item(conn, kind, f"{source['title']}", f"Stage '{stage}': {error}",
                       source_id=source["source_id"], payload={"stage": stage, "error": error, "filename": source["filename"]})


def requeue(conn: sqlite3.Connection, source_id: str) -> int:
    """Manual retry of a failed/unsupported source (e.g. after installing OCR or fixing an extractor)."""
    from ..db import queue

    conn.execute("UPDATE sources SET processing_state='captured', last_error=NULL WHERE source_id=?", (source_id,))
    return queue.enqueue(conn, "ingest.source", {"source_id": source_id, "force": True})
