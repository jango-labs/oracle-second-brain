"""Normalized document representation shared by every extractor (structure + locators preserved)."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Segment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = ""
    kind: str                       # paragraph | heading | table | page | slide | notes | rows | ocr | transcript | caption
    text: str
    locator: str                    # human-citable position: "p. 3", "slide 4", "Sheet1!A1:F25", "section: Intro > Setup"
    page: int | None = None
    slide: int | None = None
    sheet: str | None = None
    section: str | None = None      # heading path
    start_seconds: float | None = None   # transcripts
    meta: dict = Field(default_factory=dict)


class NormalizedDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = ""
    title: str = ""
    source_type: str = "document"
    author: str | None = None
    created: datetime | str | None = None
    modified: datetime | str | None = None
    url: str | None = None
    language: str | None = None
    extractor: str = ""
    extractor_version: str = "1"
    ocr_used: bool = False
    warnings: list[str] = Field(default_factory=list)
    segments: list[Segment] = Field(default_factory=list)
    meta: dict = Field(default_factory=dict)

    def full_text(self) -> str:
        return "\n\n".join(s.text for s in self.segments if s.text.strip())

    def char_count(self) -> int:
        return sum(len(s.text) for s in self.segments)


class UnsupportedFormat(Exception):
    """The file type has no extractor (yet). Recorded as a visible state, never silently dropped."""


class ExtractionError(Exception):
    """The file could not be read (corrupt, encrypted, ...)."""


class StoredOnly(Exception):
    """The original is preserved but there is nothing to extract yet (e.g. a voice note without a transcriber). Not a failure."""
