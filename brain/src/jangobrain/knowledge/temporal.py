"""Temporal fact operations. Knowledge is never overwritten: it is superseded or ended."""
from __future__ import annotations

from datetime import date

from .markdown import as_date
from .models import (Confidence, Evidence, Fact, KnowledgeObject, Origin, Relationship,
                     TemporalState)


def add_fact(obj: KnowledgeObject, statement: str, *, confidence: Confidence,
             origin: Origin = Origin.AI_EXTRACTED, evidence: list[Evidence] | None = None,
             effective_from: date | None = None, run_id: str | None = None,
             note: str | None = None) -> Fact:
    evidence = evidence or []
    if origin != Origin.USER_STATED and not evidence:
        raise ValueError("a non-user-stated fact must carry at least one Evidence record")
    for f in obj.facts:  # an identical current statement is not duplicated; evidence is merged
        if f.state == TemporalState.CURRENT and f.statement.strip().lower() == statement.strip().lower():
            known = {(e.source_id, e.locator) for e in f.evidence}
            f.evidence += [e for e in evidence if (e.source_id, e.locator) not in known]
            return f
    fact = Fact(statement=statement, confidence=confidence, origin=origin, evidence=evidence,
                effective_from=effective_from, run_id=run_id, note=note)
    obj.facts.append(fact)
    return fact


def supersede_fact(obj: KnowledgeObject, old_id: str, new_statement: str, *, effective_from: date,
                   confidence: Confidence, origin: Origin = Origin.AI_EXTRACTED,
                   evidence: list[Evidence] | None = None, run_id: str | None = None,
                   reason: str | None = None) -> Fact:
    old = obj.fact(old_id)
    if old.state != TemporalState.CURRENT:
        raise ValueError(f"fact {old_id} is {old.state.value}, only CURRENT facts can be superseded")
    start = as_date(old.effective_from)
    if start and effective_from < start:
        raise ValueError("replacement cannot take effect before the fact it replaces")
    new = Fact(statement=new_statement, confidence=confidence, origin=origin,
               evidence=evidence or [], effective_from=effective_from, supersedes=[old_id],
               run_id=run_id, note=reason)
    if origin != Origin.USER_STATED and not new.evidence:
        raise ValueError("a non-user-stated fact must carry at least one Evidence record")
    old.state = TemporalState.SUPERSEDED
    old.effective_to = effective_from
    old.superseded_by = new.id
    obj.facts.append(new)
    return new


def end_fact(obj: KnowledgeObject, fact_id: str, effective_to: date, note: str | None = None) -> Fact:
    f = obj.fact(fact_id)
    if f.state != TemporalState.CURRENT:
        raise ValueError(f"fact {fact_id} is not CURRENT")
    f.state, f.effective_to = TemporalState.PREVIOUS, effective_to
    if note:
        f.note = note
    return f


def current_facts(obj: KnowledgeObject) -> list[Fact]:
    return [f for f in obj.facts if f.state == TemporalState.CURRENT]


def facts_as_of(obj: KnowledgeObject, when: date) -> list[Fact]:
    """What was true on `when` (includes facts later superseded). Open-ended bounds are unbounded."""
    out = []
    for f in obj.facts:
        start, end = as_date(f.effective_from), as_date(f.effective_to)
        if (start is None or start <= when) and (end is None or when < end):
            out.append(f)
    return out


def history(obj: KnowledgeObject, fact_id: str) -> list[Fact]:
    """The chain of facts from the oldest ancestor to the newest descendant containing fact_id."""
    f = obj.fact(fact_id)
    while f.supersedes:
        f = obj.fact(f.supersedes[0])
    chain = [f]
    while chain[-1].superseded_by:
        chain.append(obj.fact(chain[-1].superseded_by))
    return chain


def add_relationship(obj: KnowledgeObject, type_: str, target: str, *, evidence: list[Evidence] | None = None,
                     confidence: Confidence = Confidence.EXPLICIT, effective_from: date | None = None,
                     note: str | None = None) -> Relationship:
    for r in obj.relationships:
        if r.type == type_ and r.target == target and r.state == TemporalState.CURRENT:
            known = {(e.source_id, e.locator) for e in r.evidence}
            r.evidence += [e for e in (evidence or []) if (e.source_id, e.locator) not in known]
            return r
    r = Relationship(type=type_, target=target, evidence=evidence or [], confidence=confidence,
                     effective_from=effective_from, note=note)
    obj.relationships.append(r)
    return r
