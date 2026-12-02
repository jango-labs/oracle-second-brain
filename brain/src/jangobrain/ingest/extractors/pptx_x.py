from __future__ import annotations

from pathlib import Path

from pptx import Presentation

from ..models import ExtractionError, NormalizedDocument, Segment
from . import register


def _shape_text(shape) -> list[str]:
    out = []
    if shape.has_text_frame:
        t = "\n".join(p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip())
        if t:
            out.append(t)
    if getattr(shape, "has_table", False) and shape.has_table:
        out += [" | ".join(c.text.strip() for c in r.cells) for r in shape.table.rows]
    if shape.shape_type == 6:  # group
        for s in shape.shapes:
            out += _shape_text(s)
    return out


def extract_pptx(path: Path, settings) -> NormalizedDocument:
    try:
        prs = Presentation(str(path))
    except Exception as e:  # noqa: BLE001
        raise ExtractionError(f"unreadable PPTX: {e}") from e
    cp = prs.core_properties
    doc = NormalizedDocument(title=cp.title or path.stem, author=cp.author or None, created=cp.created, extractor="pptx")
    for n, slide in enumerate(prs.slides, 1):
        parts: list[str] = []
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.has_text_frame else None
        for sh in slide.shapes:
            parts += _shape_text(sh)
        if parts:
            doc.segments.append(Segment(kind="slide", text="\n".join(parts), slide=n, locator=f"slide {n}",
                                        section=title, meta={"title": title} if title else {}))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                doc.segments.append(Segment(kind="notes", text=notes, slide=n, locator=f"slide {n} notes", section=title))
    doc.meta["slide_count"] = len(prs.slides)
    if not doc.segments:
        doc.warnings.append("no text could be extracted")
    return doc


register([".pptx"], "pptx", extract_pptx)
