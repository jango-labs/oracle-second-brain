"""Core knowledge data model: confidence, temporal state, provenance, facts, relationships."""
from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

SCHEMA_VERSION = 1


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


class Confidence(StrEnum):
    CONFIRMED = "CONFIRMED"      # user verified / authoritative record
    EXPLICIT = "EXPLICIT"        # user stated it directly
    INFERRED = "INFERRED"        # derived by the AI from evidence
    OBSERVED = "OBSERVED"        # seen in behaviour/data, not stated
    UNCERTAIN = "UNCERTAIN"
    CONFLICTING = "CONFLICTING"  # disagrees with other knowledge; awaiting review
    SUPERSEDED = "SUPERSEDED"    # permitted for imported data; see TemporalState


class TemporalState(StrEnum):
    CURRENT = "CURRENT"
    PREVIOUS = "PREVIOUS"        # was true, ended without being replaced
    SUPERSEDED = "SUPERSEDED"    # replaced by a newer fact (superseded_by)


class Origin(StrEnum):
    USER_STATED = "user_stated"
    AI_EXTRACTED = "ai_extracted"
    DERIVED = "derived"


class Evidence(BaseModel):
    """Where a fact came from. Mirrors section 9 of the specification."""
    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_type: str | None = None
    source_title: str | None = None
    location: str | None = None              # original URL or path
    captured_at: date | datetime | None = None
    locator: str | None = None               # "p. 12", "slide 4", "Sheet1!A1:C9", "section 2"
    extracted_at: datetime | None = None
    confidence: float | None = Field(None, ge=0, le=1)   # extraction confidence
    processing_version: str | None = None
    excerpt: str | None = None               # short supporting quote, optional
    run_id: str | None = None


def new_fact_id() -> str:
    return "f-" + uuid4().hex[:8]


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=new_fact_id)
    statement: str
    confidence: Confidence
    origin: Origin = Origin.AI_EXTRACTED
    state: TemporalState = TemporalState.CURRENT
    effective_from: date | None = None
    effective_to: date | None = None
    evidence: list[Evidence] = []
    supersedes: list[str] = []
    superseded_by: str | None = None
    recorded_at: datetime = Field(default_factory=utcnow)
    run_id: str | None = None
    note: str | None = None


class Relationship(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str                                 # free-form; vocabulary in _System/Taxonomy/relationships.yaml
    target: str                               # id of another knowledge object
    state: TemporalState = TemporalState.CURRENT
    confidence: Confidence = Confidence.EXPLICIT
    effective_from: date | None = None
    effective_to: date | None = None
    evidence: list[Evidence] = []
    note: str | None = None


BASE_KEYS = (
    "id", "type", "title", "aliases", "status", "created", "updated",
    "schema_version", "tags", "summary", "facts", "relationships",
)


class KnowledgeObject(BaseModel):
    """One entity-centric knowledge note. Type-specific fields live as extra top-level keys."""
    model_config = ConfigDict(extra="allow")

    id: str
    type: str
    title: str
    aliases: list[str] = []
    status: str = "active"
    created: datetime = Field(default_factory=utcnow)
    updated: datetime = Field(default_factory=utcnow)
    schema_version: int = SCHEMA_VERSION
    tags: list[str] = []
    summary: str | None = None
    facts: list[Fact] = []
    relationships: list[Relationship] = []

    # human-written Markdown body (outside the generated block); not part of frontmatter
    body: str = Field(default="", exclude=True)
    _loaded_sha: str | None = PrivateAttr(default=None)

    @property
    def attrs(self) -> dict:
        """Type-specific fields (everything that is not a base key)."""
        return dict(self.model_extra or {})

    def fact(self, fact_id: str) -> Fact:
        for f in self.facts:
            if f.id == fact_id:
                return f
        raise KeyError(f"{self.id}: no fact {fact_id}")


class SourceRecord(BaseModel):
    """Sidecar record describing one original file/capture in the source repository (built in Phase 3).

    The user's own explanation of why the item matters is stored separately from the content.
    """
    model_config = ConfigDict(extra="allow")

    source_id: str                            # also the id of the matching vault `source` object
    source_type: str                          # document | web | image | video | email | other
    title: str
    original_location: str | None = None      # URL or original path
    content_sha256: str
    mime_type: str | None = None
    size_bytes: int | None = None
    repo_path: str | None = None              # path inside the managed source repository (immutable)
    captured_at: datetime
    ingested_at: datetime | None = None
    processing_state: str = "captured"        # captured | processing | processed | failed | duplicate
    duplicate_of: str | None = None
    user_context: str | None = None           # why the user saved it
    user_context_kind: str | None = None      # text | voice
    processing_version: str | None = None
