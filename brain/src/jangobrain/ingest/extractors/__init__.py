"""Modular local extractors. Add a format by writing a module with `extract(path, settings)` and registering its extensions."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ...config import Settings
from ..models import NormalizedDocument, UnsupportedFormat

Extractor = Callable[[Path, Settings], NormalizedDocument]
REGISTRY: dict[str, tuple[str, Extractor]] = {}


def register(exts: list[str], name: str, fn: Extractor) -> None:
    for e in exts:
        REGISTRY[e.lower()] = (name, fn)


def extract(path: Path, settings: Settings) -> NormalizedDocument:
    from . import audio_x, docx_x, eml_x, html_x, image_x, pdf_x, pptx_x, text_x, xlsx_x  # noqa: F401 - registration side effects

    ext = path.suffix.lower()
    if ext not in REGISTRY:
        raise UnsupportedFormat(f"no extractor for {ext or 'files without extension'}")
    name, fn = REGISTRY[ext]
    doc = fn(path, settings)
    doc.extractor = doc.extractor or name
    for i, seg in enumerate(doc.segments, 1):
        seg.id = f"s{i:04d}"
    return doc


def supported_extensions() -> list[str]:
    from . import audio_x, docx_x, eml_x, html_x, image_x, pdf_x, pptx_x, text_x, xlsx_x  # noqa: F401

    return sorted(REGISTRY)
