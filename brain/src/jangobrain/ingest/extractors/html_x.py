from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup

from ..models import NormalizedDocument, Segment
from . import register
from .text_x import MAX_SEG, read_text

DROP = ["script", "style", "noscript", "nav", "footer", "aside", "form", "iframe", "svg", "header"]


def _meta(soup, *names) -> str | None:
    for n in names:
        t = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
        if t and t.get("content"):
            return t["content"].strip()
    return None


def extract_html(path: Path, settings) -> NormalizedDocument:
    soup = BeautifulSoup(read_text(path), "lxml")
    doc = NormalizedDocument(
        title=(_meta(soup, "og:title", "twitter:title") or (soup.title.string.strip() if soup.title and soup.title.string else path.stem)),
        author=_meta(soup, "author", "article:author"), created=_meta(soup, "article:published_time", "date", "pubdate"),
        url=(soup.find("link", rel="canonical") or {}).get("href") if soup.find("link", rel="canonical") else _meta(soup, "og:url"),
        extractor="html", source_type="web", language=(soup.html.get("lang") if soup.html else None))
    for t in soup(DROP):
        t.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    stack: list[tuple[int, str]] = []
    buf: list[str] = []

    def flush():
        text = "\n\n".join(buf).strip()
        buf.clear()
        while text:
            chunk, text = text[:MAX_SEG], text[MAX_SEG:]
            if text and "\n\n" in chunk:  # cut at a paragraph boundary
                cut = chunk.rfind("\n\n")
                text, chunk = chunk[cut + 2:] + text, chunk[:cut]
            sec = " > ".join(t for _, t in stack) or None
            doc.segments.append(Segment(kind="paragraph", text=chunk.strip(), section=sec,
                                        locator=f"section: {sec}" if sec else "page"))

    for el in root.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote", "td", "th"]):
        txt = " ".join(el.get_text(" ", strip=True).split())
        if not txt:
            continue
        if el.name[0] == "h" and el.name[1:].isdigit():
            flush()
            lvl = int(el.name[1])
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            stack.append((lvl, txt))
        else:
            buf.append(txt)
    flush()
    return doc


register([".html", ".htm", ".xhtml"], "html", extract_html)
