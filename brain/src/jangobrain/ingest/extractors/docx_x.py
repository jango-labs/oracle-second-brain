from __future__ import annotations

from pathlib import Path

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph

from ..models import ExtractionError, NormalizedDocument, Segment
from . import register
from .text_x import MAX_SEG


def extract_docx(path: Path, settings) -> NormalizedDocument:
    try:
        d = docx.Document(str(path))
    except Exception as e:  # noqa: BLE001
        raise ExtractionError(f"unreadable DOCX: {e}") from e
    cp = d.core_properties
    doc = NormalizedDocument(title=cp.title or path.stem, author=cp.author or None, created=cp.created, modified=cp.modified,
                             extractor="docx")
    stack: list[tuple[int, str]] = []
    buf: list[str] = []
    n_para = 0

    def flush():
        text = "\n".join(buf).strip()
        buf.clear()
        if text:
            sec = " > ".join(t for _, t in stack) or None
            doc.segments.append(Segment(kind="paragraph", text=text, section=sec,
                                        locator=f"section: {sec}" if sec else "document"))

    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            txt = p.text.strip()
            style = (p.style.name if p.style is not None else "") or ""
            if style.startswith("Heading") or style == "Title":
                flush()
                try:
                    lvl = 0 if style == "Title" else int(style.split()[-1])
                except ValueError:
                    lvl = 1
                while stack and stack[-1][0] >= lvl:
                    stack.pop()
                if txt:
                    stack.append((lvl, txt))
                    if style == "Title" and not cp.title:
                        doc.title = txt
            elif txt:
                n_para += 1
                buf.append(txt)
                if sum(len(x) for x in buf) > MAX_SEG:
                    flush()
        elif tag == "tbl":
            flush()
            t = Table(child, d)
            rows = [" | ".join(c.text.strip() for c in r.cells) for r in t.rows]
            if any(rows):
                sec = " > ".join(x for _, x in stack) or None
                doc.segments.append(Segment(kind="table", text="\n".join(rows), section=sec,
                                            locator=(f"table in section: {sec}" if sec else "table")))
    flush()
    if not doc.segments:
        doc.warnings.append("no text could be extracted")
    return doc


register([".docx"], "docx", extract_docx)
