from __future__ import annotations

from dataclasses import dataclass

from .markdown import FrontmatterError
from .models import BASE_KEYS, KnowledgeObject, Origin, TemporalState
from .schema import SchemaRegistry, check_value


@dataclass(frozen=True)
class Issue:
    level: str   # error | warning | info
    code: str
    message: str
    object_id: str | None = None
    path: str | None = None


def validate_object(obj: KnowledgeObject, registry: SchemaRegistry, known_ids: set[str] | None = None) -> list[Issue]:
    out: list[Issue] = []
    add = lambda level, code, msg: out.append(Issue(level, code, msg, obj.id))  # noqa: E731
    schema = registry.get(obj.type)
    if schema is None:
        add("error", "unknown_type", f"no schema for type {obj.type!r}")
        return out
    prefix = obj.id.split("-", 1)[0]
    if prefix != schema.id_prefix:
        add("warning", "id_prefix", f"id prefix {prefix!r} does not match {schema.type} prefix {schema.id_prefix!r}")
    defs = schema.field_defs()
    extras = obj.attrs
    for name in schema.required:
        if extras.get(name) in (None, "", []):
            add("error", "missing_required", f"required field {name!r} is missing")
    for name, val in extras.items():
        if name in defs:
            if val is not None and (msg := check_value(defs[name], val)):
                add("error", "bad_value", f"{name}: {msg}")
        else:
            add("info", "extra_field", f"field {name!r} is not defined by the {schema.type} schema")
    fact_ids = {f.id for f in obj.facts}
    if len(fact_ids) != len(obj.facts):
        add("error", "duplicate_fact_id", "duplicate fact ids")
    for f in obj.facts:
        if f.origin != Origin.USER_STATED and not f.evidence:
            add("error", "no_provenance", f"fact {f.id} is not user-stated and has no evidence")
        if f.state == TemporalState.SUPERSEDED and not f.superseded_by:
            add("error", "dangling_supersession", f"fact {f.id} is SUPERSEDED without superseded_by")
        for ref in [*f.supersedes, *([f.superseded_by] if f.superseded_by else [])]:
            if ref not in fact_ids:
                add("error", "dangling_supersession", f"fact {f.id} references unknown fact {ref}")
        if f.effective_from and f.effective_to and f.effective_to < f.effective_from:
            add("error", "bad_dates", f"fact {f.id} ends before it starts")
        if known_ids is not None:
            for e in f.evidence:
                if e.source_id not in known_ids:
                    add("warning", "unresolved_source", f"fact {f.id} cites unknown source {e.source_id}")
    if known_ids is not None:
        for r in obj.relationships:
            if r.target not in known_ids:
                add("warning", "dangling_relationship", f"{r.type} -> unknown object {r.target}")
        for name, d in defs.items():
            v = extras.get(name)
            refs = [v] if d.type == "ref" and v else (v if d.type == "refs" and isinstance(v, list) else [])
            for t in refs:
                if t not in known_ids:
                    add("warning", "dangling_reference", f"{name} -> unknown object {t}")
    return out


def validate_vault(vault) -> list[Issue]:
    """Whole-vault check: parse errors, duplicate ids, per-object validation."""
    out: list[Issue] = []
    objs, errors, dupes = vault.scan()
    for path, msg in errors:
        out.append(Issue("error", "parse_error", msg, path=path))
    for i, paths in dupes.items():
        out.append(Issue("error", "duplicate_id", f"id {i} appears in {paths}", object_id=i))
    ids = set(objs)
    for o in objs.values():
        out += validate_object(o, vault.registry, ids)
    return out


__all__ = ["Issue", "validate_object", "validate_vault", "FrontmatterError", "BASE_KEYS"]
