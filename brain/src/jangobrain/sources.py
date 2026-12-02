"""Managed, immutable source repository with hashing, duplicate detection and metadata records.

Layout (under settings.sources_dir):
  <category>/<sha[:2]>/<sha>/<original filename>   read-only original (never rewritten by processing)
  records/<source_id>.json                          durable SourceRecord sidecar (authoritative metadata)
  inbox/                                            drop folder; files are captured then removed from the inbox
SQLite tables `sources` / `capture_events` are an index that can be rebuilt from records/ (rebuild_index).
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .config import Settings
from .db import queue
from .knowledge.models import SourceRecord

CATEGORIES = ("documents", "web", "images", "video", "email", "other")
DOC_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".md", ".markdown", ".csv", ".rtf", ".json"}
WEB_EXT = {".html", ".htm", ".xhtml"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
VID_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
MAIL_EXT = {".eml", ".mbox"}
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".webm", ".ogg", ".caf", ".aac", ".opus"}
_SAFE = re.compile(r"[^A-Za-z0-9._ ()\-]+")


class ForbiddenSource(ValueError):
    """Lightroom RAW files / catalogs are never ingested (final edited photos come from PhotoVault)."""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def categorize(filename: str, hint: str | None = None) -> tuple[str, str]:
    """-> (category directory, source_type)."""
    ext = Path(filename).suffix.lower()
    if hint == "web" or ext in WEB_EXT:
        return "web", "web"
    if hint == "video" or ext in VID_EXT:
        return "video", "video"
    if ext in IMG_EXT:
        return "images", "image"
    if ext in MAIL_EXT:
        return "email", "email"
    if ext in AUDIO_EXT:
        return "other", "other"
    if ext in DOC_EXT:
        return "documents", "document"
    return "other", "other"


def safe_name(name: str) -> str:
    n = _SAFE.sub("_", Path(name).name).strip(" .") or "file"
    return n[:120]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class CaptureResult:
    source_id: str
    duplicate: bool
    job_id: int | None
    state: str


class SourceRepository:
    def __init__(self, settings: Settings, conn: sqlite3.Connection):
        self.s, self.conn = settings, conn
        self.root = settings.sources_dir
        self.records = self.root / "records"

    # ---- setup ----
    def ensure_dirs(self) -> None:
        for c in (*CATEGORIES, "records", "inbox"):
            (self.root / c).mkdir(parents=True, exist_ok=True)

    # ---- lookup ----
    def get(self, source_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()

    def by_hash(self, sha: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM sources WHERE content_sha256=?", (sha,)).fetchone()

    def original_path(self, source_id: str) -> Path:
        row = self.get(source_id)
        if row is None:
            raise KeyError(source_id)
        return self.root / row["repo_path"]

    # ---- capture ----
    def capture_file(self, path: Path, *, title: str | None = None, original_location: str | None = None,
                     user_context: str | None = None, user_context_kind: str | None = None,
                     channel: str = "api", hint: str | None = None, filename: str | None = None,
                     enqueue: bool = True, previous_version_of: str | None = None) -> CaptureResult:
        """Preserve an original, detect duplicates, write its record, queue processing. Never alters `path`."""
        self.ensure_dirs()
        path = Path(path)
        from .connectors.photovault import is_raw

        if is_raw(filename or path.name):
            raise ForbiddenSource("RAW photos and Lightroom catalogs are not ingested; final edited images belong to PhotoVault")
        sha = sha256_file(path)
        now = now_iso()
        existing = self.by_hash(sha)
        if existing is not None:
            # duplicate: no new source, no new knowledge; but keep the capture event and any new user context
            self.conn.execute(
                "INSERT INTO capture_events (source_id, captured_at, duplicate, original_location, user_context, channel) "
                "VALUES (?,?,?,?,?,?)", (existing["source_id"], now, 1, original_location, user_context, channel))
            if user_context and not existing["user_context"]:
                self.conn.execute("UPDATE sources SET user_context=?, user_context_kind=? WHERE source_id=?",
                                  (user_context, user_context_kind, existing["source_id"]))
                self._write_record(existing["source_id"])
            return CaptureResult(existing["source_id"], True, None, existing["processing_state"])

        fname = safe_name(filename or path.name)
        category, source_type = categorize(fname, hint)
        source_id = f"src-{sha[:12]}"
        if self.get(source_id) is not None:  # 48-bit prefix collision: widen
            source_id = f"src-{sha[:20]}"
        rel = Path(category) / sha[:2] / sha / fname
        dest = self.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{uuid.uuid4().hex}.part")
        shutil.copyfile(path, tmp)
        if sha256_file(tmp) != sha:  # verify the copy before it becomes the original
            tmp.unlink(missing_ok=True)
            raise OSError("copy verification failed; original not preserved")
        os.replace(tmp, dest)
        dest.chmod(0o444)
        try:
            self.conn.execute(
                "INSERT INTO sources (source_id, content_sha256, source_type, category, title, filename, original_location, "
                "repo_path, mime_type, size_bytes, captured_at, processing_state, user_context, user_context_kind, "
                "capture_channel, previous_version_of) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (source_id, sha, source_type, category, title or Path(fname).stem, fname, original_location, str(rel),
                 mimetypes.guess_type(fname)[0], dest.stat().st_size, now, "captured", user_context, user_context_kind,
                 channel, previous_version_of))
            self.conn.execute(
                "INSERT INTO capture_events (source_id, captured_at, duplicate, original_location, user_context, channel) "
                "VALUES (?,?,?,?,?,?)", (source_id, now, 0, original_location, user_context, channel))
            self._write_record(source_id)
        except Exception:
            dest.chmod(0o644)
            dest.unlink(missing_ok=True)
            raise
        job_id = queue.enqueue(self.conn, "ingest.source", {"source_id": source_id}) if enqueue else None
        return CaptureResult(source_id, False, job_id, "captured")

    def capture_text(self, text: str, *, title: str | None = None, original_location: str | None = None,
                     user_context: str | None = None, channel: str = "api", **kw) -> CaptureResult:
        """Selected text / clipboard / quick note become a Markdown original."""
        tmp = self.s.temp_dir / f"{uuid.uuid4().hex}.md"
        self.s.temp_dir.mkdir(parents=True, exist_ok=True)
        body = (f"# {title}\n\n" if title else "") + text
        tmp.write_text(body, encoding="utf-8")
        try:
            return self.capture_file(tmp, title=title or (text.strip().splitlines()[0][:80] if text.strip() else "Note"),
                                     original_location=original_location, user_context=user_context, channel=channel,
                                     filename=f"{safe_name(title or 'note')}.md", **kw)
        finally:
            tmp.unlink(missing_ok=True)

    # ---- records ----
    def record(self, source_id: str) -> SourceRecord:
        r = self.get(source_id)
        if r is None:
            raise KeyError(source_id)
        return SourceRecord(
            source_id=r["source_id"], source_type=r["source_type"], title=r["title"],
            original_location=r["original_location"], content_sha256=r["content_sha256"], mime_type=r["mime_type"],
            size_bytes=r["size_bytes"], repo_path=r["repo_path"], captured_at=r["captured_at"],
            ingested_at=r["ingested_at"], processing_state=r["processing_state"], user_context=r["user_context"],
            user_context_kind=r["user_context_kind"], category=r["category"], filename=r["filename"],
            capture_channel=r["capture_channel"], previous_version_of=r["previous_version_of"])

    def _write_record(self, source_id: str) -> None:
        self.records.mkdir(parents=True, exist_ok=True)
        data = self.record(source_id).model_dump(mode="json")
        p = self.records / f"{source_id}.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
        os.replace(tmp, p)

    def set_state(self, source_id: str, state: str, error: str | None = None) -> None:
        ing = now_iso() if state == "processed" else None
        self.conn.execute("UPDATE sources SET processing_state=?, last_error=?, ingested_at=COALESCE(?, ingested_at) "
                          "WHERE source_id=?", (state, error, ing, source_id))
        self._write_record(source_id)

    # ---- maintenance ----
    def rebuild_index(self) -> int:
        """Recreate the SQLite index from records/ (the durable metadata). Returns sources indexed."""
        n = 0
        for f in sorted(self.records.glob("src-*.json")):
            d = json.loads(f.read_text())
            if self.get(d["source_id"]):
                continue
            self.conn.execute(
                "INSERT INTO sources (source_id, content_sha256, source_type, category, title, filename, original_location, "
                "repo_path, mime_type, size_bytes, captured_at, ingested_at, processing_state, user_context, "
                "user_context_kind, capture_channel, previous_version_of) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d["source_id"], d["content_sha256"], d["source_type"], d.get("category", "other"), d["title"],
                 d.get("filename"), d.get("original_location"), d["repo_path"], d.get("mime_type"), d.get("size_bytes"),
                 d["captured_at"], d.get("ingested_at"), d.get("processing_state", "captured"), d.get("user_context"),
                 d.get("user_context_kind"), d.get("capture_channel"), d.get("previous_version_of")))
            n += 1
        return n

    def verify(self) -> list[dict]:
        """Integrity check: every source's original exists and still matches its hash. Returns problems."""
        problems = []
        for r in self.conn.execute("SELECT source_id, content_sha256, repo_path FROM sources"):
            p = self.root / r["repo_path"]
            if not p.exists():
                problems.append({"source_id": r["source_id"], "problem": "missing_original"})
            elif sha256_file(p) != r["content_sha256"]:
                problems.append({"source_id": r["source_id"], "problem": "hash_mismatch"})
            elif not (self.records / f"{r['source_id']}.json").exists():
                problems.append({"source_id": r["source_id"], "problem": "missing_record"})
        return problems
