from __future__ import annotations

import re
from pathlib import Path

import yaml

from ..models import NormalizedDocument, Segment
from . import register

MAX_SEG = 1500


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeError:
            continue
    return raw.decode("latin-1")


def _pack(paras: list[str], section: str | None, first_line: int = 1) -> list[Segment]:
    """Group paragraphs into segments of ~MAX_SEG chars, keeping the heading path as the locator."""
    segs, buf = [], []
    size = 0
    for p in paras:
        if size + len(p) > MAX_SEG and buf:
            segs.append(buf)
            buf, size = [], 0
        buf.append(p)
        size += len(p)
    if buf:
        segs.append(buf)
    return [Segment(kind="paragraph", text="\n\n".join(b), section=section,
                    locator=f"section: {section}" if section else "text") for b in segs]


def extract_markdown(path: Path, settings) -> NormalizedDocument:
    text = read_text(path)
    meta: dict = {}
    m = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if m:
        try:
            fm = yaml.safe_load(m.group(1))
            meta = fm if isinstance(fm, dict) else {}
        except yaml.YAMLError:
            meta = {}
        text = text[m.end():]
    doc = NormalizedDocument(title=str(meta.get("title") or path.stem), extractor="markdown",
                             author=(meta.get("author") if isinstance(meta.get("author"), str) else None),
                             created=str(meta["date_published"]) if meta.get("date_published") else None,
                             url=str(meta["url"]) if meta.get("url") else None,
                             meta={"frontmatter": {k: str(v) for k, v in meta.items()}} if meta else {})
    stack: list[tuple[int, str]] = []
    cur: list[str] = []
    in_code = False

    def flush():
        paras = [p.strip() for p in re.split(r"\n\s*\n", "\n".join(cur)) if p.strip()]
        if paras:
            doc.segments += _pack(paras, " > ".join(t for _, t in stack) or None)
        cur.clear()

    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        h = None if in_code else re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if h:
            flush()
            level = len(h.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, h.group(2)))
            if not doc.title or doc.title == path.stem:
                if level == 1:
                    doc.title = h.group(2)
        else:
            cur.append(line)
    flush()
    return doc


def extract_plain(path: Path, settings) -> NormalizedDocument:
    text = read_text(path)
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    doc = NormalizedDocument(title=path.stem, extractor="text")
    doc.segments = _pack(paras, None)
    for i, s in enumerate(doc.segments, 1):
        s.locator = f"part {i}"
    return doc


register([".md", ".markdown"], "markdown", extract_markdown)
register([".txt", ".csv", ".json", ".rtf"], "text", extract_plain)
