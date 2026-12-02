"""Markdown + YAML frontmatter (de)serialisation.

Frontmatter is authoritative. A generated block (between markers) mirrors it for
human reading in Obsidian and is always rebuilt; everything outside it is the
user's body text and is preserved.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from enum import Enum

import yaml

from .models import BASE_KEYS, KnowledgeObject, TemporalState
from .schema import TypeSchema

START = "<!-- brain:generated:start (rebuilt automatically; edit the frontmatter or the text above) -->"
END = "<!-- brain:generated:end -->"
_GEN_RE = re.compile(re.escape("<!-- brain:generated:start") + r".*?" + re.escape(END), re.S)
_FM_RE = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)


class FrontmatterError(ValueError):
    pass


def _plain(v):
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items() if x is not None and x != [] and x != {}}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


class _NoAliasDumper(yaml.SafeDumper):
    def ignore_aliases(self, data) -> bool:  # keep notes readable: never emit &anchors / *aliases
        return True


def dump_frontmatter(obj: KnowledgeObject, schema: TypeSchema | None) -> str:
    raw = obj.model_dump(mode="python")
    extras = {k: v for k, v in raw.items() if k not in BASE_KEYS}
    if schema:
        order = list(schema.fields)
        extras = {k: extras[k] for k in order if k in extras} | {k: v for k, v in extras.items() if k not in order}
    ordered = {k: raw[k] for k in BASE_KEYS if k in raw and k not in ("facts", "relationships")}
    ordered |= extras
    for k in ("facts", "relationships"):
        ordered[k] = raw[k]
    return yaml.dump(_plain(ordered), Dumper=_NoAliasDumper, sort_keys=False, allow_unicode=True, width=10_000)


def parse(text: str) -> tuple[dict, str]:
    m = _FM_RE.match(text)
    if not m:
        raise FrontmatterError("no YAML frontmatter")
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        raise FrontmatterError(f"invalid YAML: {e}") from e
    if not isinstance(data, dict):
        raise FrontmatterError("frontmatter is not a mapping")
    body = _GEN_RE.sub("", m.group(2)).strip("\n")
    return data, body


def _src(e) -> str:
    return f"{e.source_title or e.source_id}" + (f", {e.locator}" if e.locator else "") + f" [{e.source_id}]"


def _generated(obj: KnowledgeObject, title_of: Callable[[str], str | None]) -> str:
    def link(i: str) -> str:
        t = title_of(i)
        return f"[[{t}]]" if t else f"`{i}`"

    def line(f) -> str:
        span = ""
        if f.effective_from or f.effective_to:
            span = f" ({f.effective_from or '…'} → {f.effective_to or 'now'})"
        ev = "; ".join(_src(e) for e in f.evidence) or ("stated by user" if f.origin.value == "user_stated" else "no evidence")
        return f"- {f.statement}{span} — *{f.confidence.value}* — {ev} `{f.id}`"

    cur = [f for f in obj.facts if f.state == TemporalState.CURRENT]
    old = [f for f in obj.facts if f.state != TemporalState.CURRENT]
    out = [START, ""]
    if cur:
        out += ["## Current knowledge", *map(line, cur), ""]
    if old:
        out += ["## History", *[f"{line(f)} — **{f.state.value}**" + (f" → `{f.superseded_by}`" if f.superseded_by else "") for f in old], ""]
    if obj.relationships:
        out += ["## Relationships"]
        for r in obj.relationships:
            tag = "" if r.state == TemporalState.CURRENT else f" ({r.state.value})"
            out.append(f"- {r.type}: {link(r.target)}{tag}")
        out.append("")
    out.append(END)
    return "\n".join(out)


def render(obj: KnowledgeObject, schema: TypeSchema | None, title_of: Callable[[str], str | None]) -> str:
    body = obj.body.strip("\n") or f"# {obj.title}"
    return f"---\n{dump_frontmatter(obj, schema)}---\n\n{body}\n\n{_generated(obj, title_of)}\n"


def as_date(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    return v if isinstance(v, date) else date.fromisoformat(str(v))
