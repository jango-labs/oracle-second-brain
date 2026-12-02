"""Clean local snapshot of a web page: readable content + provenance metadata, no scripts/ads/chrome."""
from __future__ import annotations

import re
from datetime import UTC, datetime

import trafilatura
import yaml

MIN_CHARS = 200


class NoReadableContent(Exception):
    pass


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "page"


def build_snapshot(html: bytes, url: str, user_title: str | None = None) -> tuple[str, dict]:
    """-> (markdown snapshot text, metadata). Raises NoReadableContent if the page has no extractable article text."""
    text = html.decode("utf-8", errors="replace")
    doc = trafilatura.bare_extraction(text, url=url, with_metadata=True, include_comments=False, include_tables=True, include_links=False)
    body = ""
    meta = {}
    if doc is not None:
        d = doc.as_dict() if hasattr(doc, "as_dict") else dict(doc)
        body = (d.get("text") or "").strip()
        meta = {k: d.get(k) for k in ("title", "author", "date", "sitename", "description", "language") if d.get(k)}
    if len(body) < MIN_CHARS:
        raise NoReadableContent("no readable article text found (the page may need JavaScript or a login, or is mostly navigation)")
    title = user_title or meta.get("title") or url
    fm = {"title": title, "url": url, "captured_at": datetime.now(UTC).isoformat(timespec="seconds"), "source_type": "web",
          **({"author": meta["author"]} if meta.get("author") else {}), **({"date_published": str(meta["date"])} if meta.get("date") else {}),
          **({"site": meta["sitename"]} if meta.get("sitename") else {}), **({"language": meta["language"]} if meta.get("language") else {})}
    md = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n\n" + f"# {title}\n\n" + body + "\n"
    return md, {**fm, "characters": len(body)}
