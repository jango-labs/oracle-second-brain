"""Applies planned knowledge actions inside a vault Transaction. Shared by the automatic processor and by review approvals."""
from __future__ import annotations

from datetime import date

from ..knowledge.models import Confidence, Evidence, Origin
from ..knowledge.temporal import add_fact, add_relationship, supersede_fact
from ..knowledge.vault import Transaction
from .resolve import EntityIndex, norm

TYPE_DEFAULTS = {"trip_status": "idea", "project_status": "idea", "decision_status": "proposed"}


def new_entity_fields(schema, domain: str | None) -> dict:
    out = {}
    for name in schema.required:
        if name in TYPE_DEFAULTS:
            out[name] = TYPE_DEFAULTS[name]
        elif name == "domain":
            out[name] = domain or "general"
        else:
            out[name] = "unknown"
    return out


def _date(v) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def ensure_source_note(tx: Transaction, conn, source_id: str) -> None:
    if source_id in tx._paths:
        return
    row = conn.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    if row is None:
        return
    tx.create("source", row["title"], id=source_id, tags=[], source_type=row["source_type"], content_sha256=row["content_sha256"],
              original_location=row["original_location"] or None, captured_at=_date(row["captured_at"]),
              repo_path=row["repo_path"], user_context=row["user_context"] or None)


class Executor:
    def __init__(self, tx: Transaction, idx: EntityIndex, conn, domain: str | None = None):
        self.tx, self.idx, self.conn, self.domain = tx, idx, conn, domain
        self.created: dict[tuple[str, str], object] = {}
        self.stats = {"objects_created": 0, "facts_added": 0, "facts_superseded": 0, "relationships_added": 0, "sources_linked": 0}

    def obj(self, ref: dict):
        if ref.get("id"):
            return self.tx.get(ref["id"])
        key = (norm(ref["name"]), ref["type"])
        if key in self.created:
            return self.created[key]
        schema = self.tx.vault.registry.get(ref["type"]) or self.tx.vault.registry.get("topic")
        aliases = [a for a in ref.get("aliases", []) if norm(a) != norm(ref["name"])]
        fields = new_entity_fields(schema, self.domain)
        defs = schema.field_defs()
        for k, v in (ref.get("attrs") or {}).items():          # e.g. a trip's dates/status taken from a booking confirmation
            if k in defs and v not in (None, ""):
                fields[k] = _date(v) if defs[k].type == "date" else v
        o = self.tx.create(schema.type, ref["name"], aliases=aliases, tags=[], **fields)
        self.idx.add(o)
        self.created[key] = o
        self.stats["objects_created"] += 1
        return o

    def _evidence(self, ev: dict | None) -> list[Evidence]:
        if not ev:
            return []
        ensure_source_note(self.tx, self.conn, ev["source_id"])
        self.stats["sources_linked"] += 1
        return [Evidence(**{**ev, "run_id": self.tx.run_id})]

    def apply(self, action: dict) -> None:
        op = action["op"]
        if op == "add_fact":
            o = self.obj(action["entity"])
            fp = action["fact"]
            before = len(o.facts)
            add_fact(o, fp["statement"], confidence=Confidence(fp["confidence"]), origin=Origin(fp["origin"]),
                     evidence=self._evidence(fp.get("evidence")), effective_from=_date(fp.get("effective_from")),
                     run_id=self.tx.run_id, note=fp.get("note"))
            self.stats["facts_added"] += len(o.facts) - before
            self.tx.touch(o)
        elif op == "supersede":
            o = self.obj(action["entity"])
            fp = action["fact"]
            supersede_fact(o, action["old_fact_id"], fp["statement"], effective_from=_date(action["effective_from"]) or date.today(),
                           confidence=Confidence(fp["confidence"]), origin=Origin(fp["origin"]), evidence=self._evidence(fp.get("evidence")),
                           run_id=self.tx.run_id, reason=action.get("reason"))
            self.stats["facts_superseded"] += 1
            self.tx.touch(o)
        elif op == "relationship":
            s, t = self.obj(action["subject"]), self.obj(action["object"])
            if s.id != t.id:
                add_relationship(s, action["type"], t.id, evidence=self._evidence(action.get("evidence")),
                                 confidence=Confidence(action.get("confidence", "INFERRED")))
                self.stats["relationships_added"] += 1
                self.tx.touch(s)
        else:
            raise ValueError(f"unknown action {op}")
