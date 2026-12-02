"""Turn knowledge notes and normalized source documents into retrievable chunks (all derived, all rebuildable)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from ..ingest.models import NormalizedDocument
from ..knowledge.models import KnowledgeObject, TemporalState

SOURCE_CHUNK_CHARS = 900
BODY_CHUNK_CHARS = 1000


@dataclass
class Chunk:
    chunk_id: str
    kind: str                       # note | fact | body | source | context
    text: str
    title: str = ""
    scope: str = "brain"            # brain | web | email | photos
    object_id: str | None = None
    object_type: str | None = None
    fact_id: str | None = None
    state: str | None = None        # CURRENT | PREVIOUS | SUPERSEDED (facts)
    confidence: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    source_ids: list[str] = field(default_factory=list)
    source_id: str | None = None
    source_type: str | None = None
    locator: str | None = None
    section: str | None = None
    url: str | None = None
    captured_at: str | None = None
    updated_at: str | None = None
    meta: dict = field(default_factory=dict)

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(f"{self.title}\n{self.text}".encode()).hexdigest()[:24]


def scope_for_source(source_type: str) -> str:
    return {"web": "web", "video": "web", "email": "email"}.get(source_type, "brain")


def _d(v) -> str | None:
    return str(v) if v is not None else None


def knowledge_chunks(obj: KnowledgeObject, title_of=lambda i: None) -> list[Chunk]:
    out: list[Chunk] = []
    attrs = "; ".join(f"{k}: {v}" for k, v in obj.attrs.items() if v not in (None, "", []))
    rels = "; ".join(f"{r.type} {title_of(r.target) or r.target}" for r in obj.relationships if r.state == TemporalState.CURRENT)
    head = [f"{obj.title} ({obj.type.replace('_', ' ')})"]
    if obj.aliases:
        head.append("Also known as: " + ", ".join(obj.aliases))
    if obj.summary:
        head.append(obj.summary)
    if attrs:
        head.append(attrs)
    if rels:
        head.append("Related: " + rels)
    srcs = sorted({e.source_id for f in obj.facts for e in f.evidence})
    out.append(Chunk(f"note:{obj.id}", "note", ". ".join(head), obj.title, "brain", obj.id, obj.type, source_ids=srcs,
                     updated_at=_d(obj.updated), meta={"tags": obj.tags}))
    for f in obj.facts:
        dates = ""
        if f.effective_from or f.effective_to:
            dates = f" (from {f.effective_from or 'unknown'} to {f.effective_to or 'now'})"
        out.append(Chunk(f"fact:{obj.id}:{f.id}", "fact", f"{obj.title}: {f.statement}{dates}", obj.title, "brain", obj.id,
                         obj.type, f.id, f.state.value, f.confidence.value, _d(f.effective_from), _d(f.effective_to),
                         sorted({e.source_id for e in f.evidence}), updated_at=_d(f.recorded_at),
                         meta={"origin": f.origin.value, "superseded_by": f.superseded_by,
                               "evidence": [{"source_id": e.source_id, "source_title": e.source_title, "locator": e.locator,
                                             "location": e.location, "captured_at": _d(e.captured_at), "confidence": e.confidence,
                                             "processing_version": e.processing_version} for e in f.evidence]}))
    body = obj.body.strip()
    if body and body != f"# {obj.title}":
        paras, buf, n = [p for p in body.split("\n\n") if p.strip()], [], 0
        parts: list[str] = []
        for p in paras:
            if n + len(p) > BODY_CHUNK_CHARS and buf:
                parts.append("\n\n".join(buf))
                buf, n = [], 0
            buf.append(p)
            n += len(p)
        if buf:
            parts.append("\n\n".join(buf))
        for i, t in enumerate(parts, 1):
            out.append(Chunk(f"body:{obj.id}:{i}", "body", t, obj.title, "brain", obj.id, obj.type, updated_at=_d(obj.updated)))
    return out


def source_chunks(doc: NormalizedDocument, source_row: dict) -> list[Chunk]:
    sid, stype = source_row["source_id"], source_row["source_type"]
    scope = scope_for_source(stype)
    title = doc.title or source_row["title"]
    base = dict(title=title, scope=scope, source_id=sid, source_type=stype, url=source_row.get("original_location"),
                captured_at=source_row.get("captured_at"))
    out: list[Chunk] = []
    cur: list = []
    size = 0

    def flush():
        nonlocal cur, size
        if not cur:
            return
        first, last = cur[0], cur[-1]
        loc = first.locator if first.locator == last.locator else f"{first.locator} – {last.locator}"
        out.append(Chunk(f"src:{sid}:{first.id}-{last.id}", "source", "\n".join(s.text for s in cur), locator=loc,
                         section=first.section, **base))
        cur, size = [], 0

    for seg in doc.segments:
        same_ctx = cur and (seg.page, seg.slide, seg.sheet) == (cur[-1].page, cur[-1].slide, cur[-1].sheet)
        if cur and (size + len(seg.text) > SOURCE_CHUNK_CHARS or not same_ctx or seg.kind != cur[-1].kind):
            flush()
        cur.append(seg)
        size += len(seg.text)
    flush()
    if source_row.get("user_context"):
        out.append(Chunk(f"ctx:{sid}", "context", f"Why saved: {source_row['user_context']}", locator="user context", **base))
    return out


def meta_json(c: Chunk) -> str:
    return json.dumps(c.meta)
