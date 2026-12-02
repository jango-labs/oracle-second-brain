"""Knowledge processor: classify -> entities -> facts -> resolve/plan -> write -> index, as observable pipeline stages."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

from .. import review
from ..ai import tasks as T
from ..ai.base import ProviderUnavailable
from ..ai.provider import get_provider
from ..ingest.models import Segment
from ..ingest.pipeline import PipelineContext, register_stage
from ..knowledge.models import TemporalState
from ..knowledge.vault import Vault
from . import gate as G
from .executor import Executor
from .resolve import EntityIndex, norm, variants

log = logging.getLogger("jangobrain.processor")
USER_AUTHORED_CHANNELS = {"vault-inbox", "text", "voice", "note", "conversation"}
WARRANTY_RE = re.compile(r"(?i)\b(warranty|warranties|protection plan|service contract|extended coverage|care plan|applecare)\b")
BOOKING_RE = re.compile(r"(?i)\b(booking|reservation|itinerary|confirmation|e-?ticket|boarding|flight|hotel|check-?in)\b")
STOP = set("the a an and or of to in on for with is are was were be been it this that as at by from".split())


def _provider(pc: PipelineContext):
    if "provider" not in pc.notes:
        pc.notes["provider"] = get_provider(pc.settings)
    return pc.notes["provider"]


def _enabled(pc) -> bool:
    if pc.notes.get("sensitive"):
        return False                      # never mine knowledge from documents holding sensitive identifiers
    return pc.settings.processing.enabled and pc.doc is not None and bool(pc.doc.segments or pc.source["user_context"])


def windows(pc: PipelineContext) -> list[list[Segment]]:
    segs = list(pc.doc.segments)
    ctx = None
    if pc.source["user_context"]:
        ctx = Segment(id="ctx", kind="context", text=f"User's note on why this was saved: {pc.source['user_context']}", locator="user context")
    out, cur, n = [], [], 0
    for s in segs:
        if cur and n + len(s.text) > pc.settings.processing.window_chars:
            out.append(cur)
            cur, n = [], 0
        cur.append(s)
        n += len(s.text)
    if cur:
        out.append(cur)
    out = out[: pc.settings.processing.max_windows]
    if ctx is not None:
        out.append([ctx])                      # separate window: the user's own note is mined on its own, never mixed into the document's
    return out


# ---------------- stages ----------------
def stage_classify(pc: PipelineContext) -> dict:
    if not _enabled(pc):
        return {"skipped": "processing disabled or nothing to process"}
    wins = windows(pc)
    pc.notes["windows"] = wins
    obj, meta = T.classify(_provider(pc), pc.doc.title or pc.source["title"], wins[0])
    if obj is None:
        raise RuntimeError(f"classification failed: {meta.error}")
    pc.notes["classification"] = obj
    total = len(pc.doc.segments)
    kept = sum(len(w) for w in wins)
    return {**obj.model_dump(), "windows": len(wins), "truncated": kept < total}


def stage_entities(pc: PipelineContext) -> dict:
    if "windows" not in pc.notes:
        return {"skipped": True}
    ents: dict[str, dict] = {}
    for w in pc.notes["windows"]:
        obj, meta = T.extract_entities(_provider(pc), pc.doc.title, w)
        if obj is None:
            raise RuntimeError(f"entity extraction failed: {meta.error}")
        for m in obj.entities:
            k = norm(m.name)
            mine = {norm(n) for n in pc.settings.processing.my_names} | {v for n in pc.settings.processing.my_names for v in variants(n, "person")}
            if k in mine or (m.type == "person" and set(variants(m.name, "person")) & mine):
                continue                             # that is you (also in airline style, e.g. EXAMPLE/ALEX): not an entity to profile
            if G.junk_entity_name(m.name):
                continue                             # an email address, a date or an order number is not an entity
            if not k or k == norm(pc.doc.title or "") or k == norm(pc.source["title"]):
                continue                             # the document itself is a source, not an entity
            e = ents.setdefault(k, {"name": m.name, "type": m.type, "aliases": set(), "segments": set()})
            e["aliases"] |= set(m.aliases)
            e["segments"] |= set(m.segment_ids)
    pc.notes["entities"] = ents
    return {"entities": len(ents), "names": [e["name"] for e in ents.values()][:30]}


def stage_facts(pc: PipelineContext) -> dict:
    if "entities" not in pc.notes:
        return {"skipped": True}
    ents = pc.notes["entities"]
    names = [e["name"] for e in ents.values()][:20]
    facts, rels, dropped = [], [], 0
    for w in pc.notes["windows"]:
        ids = {s.id for s in w}
        f, meta = T.extract_facts(_provider(pc), pc.doc.title, names, w)
        if f is None:
            raise RuntimeError(f"fact extraction failed: {meta.error}")
        for x in f.facts:
            if x.segment_id in ids and x.statement.strip():
                facts.append((x, w))
            else:
                dropped += 1                       # a fact must cite a segment of the text it was extracted from
        if len(names) >= 2:
            r, meta = T.extract_relationships(_provider(pc), pc.doc.title, names, w)
            if r:
                rels += [(x, w) for x in r.relationships if x.segment_id in ids]
    pc.notes["facts"], pc.notes["rels"] = facts, rels
    extra = {}
    cls = pc.notes.get("classification")
    if cls is not None and BOOKING_RE.search(f"{cls.doc_kind} {pc.doc.title or ''}"):
        windows_ = pc.notes["windows"]
        t, meta = T.extract_trip(_provider(pc), pc.doc.title, windows_[0])
        if t is not None and t.is_booking and t.destination.strip() and t.segments:
            ids = {sg.id for w in windows_ for sg in w}
            t.segments = [sg for sg in t.segments if sg.segment_id in ids]
            pc.notes["trip"] = t
            extra = {"trip": t.destination, "trip_segments": len(t.segments)}
    if cls is not None and WARRANTY_RE.search(f"{cls.doc_kind} {pc.doc.title or ''}"):
        try:
            extra.update(_record_warranty(pc))
        except ProviderUnavailable:
            raise
        except Exception as e:             # never fail ingestion over the reminder feature
            log.warning("warranty extraction failed: %s", e)
    return {"facts": len(facts), "relationships": len(rels), "dropped_invalid_citation": dropped, **extra}


def _record_warranty(pc: PipelineContext) -> dict:
    """Warranty notes drive the Renewals card. One note per source (stable id) so reprocessing never duplicates."""
    from datetime import date as _date

    from ..knowledge.models import Confidence, Evidence, Origin
    from ..knowledge.temporal import add_fact

    w = pc.notes["windows"][0]
    t, _ = T.extract_warranty(_provider(pc), pc.doc.title, w)
    if t is None or not t.is_warranty or t.product.strip().lower() in {"", "null", "none", "n/a", "na", "unknown", "product", "item"}:
        return {}
    def iso(v):
        try:
            return _date.fromisoformat(str(v)[:10]) if v else None
        except ValueError:
            return None
    start, end = iso(t.start_date), iso(t.end_date)
    seg = next((sg for sg in w if sg.id == t.segment_id), w[0])
    vault = Vault(pc.settings.vault_dir)
    wid = f"warranty-{pc.source['source_id'].removeprefix('src-')}"
    try:
        vault.get(wid)
        return {"warranty": "exists"}
    except KeyError:
        pass
    with vault.transaction("processor", f"Warranty from {pc.source['source_id']}") as tx:
        o = tx.create("warranty", f"{t.product.strip()} warranty", id=wid, tags=[], provider=t.provider.strip() or None, plan=t.plan.strip() or None,
                      start_date=start, end_date=end, warranty_status="active")
        desc = f"{t.product.strip()} is covered by {t.provider.strip() or 'a warranty/protection plan'}" + (f" ({t.plan.strip()})" if t.plan.strip() else "") + \
               (f" until {end}." if end else ".")
        add_fact(o, desc, confidence=Confidence.OBSERVED, origin=Origin.AI_EXTRACTED, run_id=tx.run_id, evidence=[Evidence(**{**_evidence(pc, seg, 0.8), "run_id": tx.run_id})])
    return {"warranty": wid}


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", s.lower()) if t not in STOP and len(t) > 1}


def _similar(statement: str, obj, k: int = 3):
    a = _tokens(statement)
    scored = []
    for f in obj.facts:
        if f.state != TemporalState.CURRENT:
            continue
        b = _tokens(f.statement)
        j = len(a & b) / len(a | b) if a | b else 0
        if j >= 0.2:
            scored.append((j, f))
    return [f for _, f in sorted(scored, key=lambda x: -x[0])[:k]]


def _fp_hash(*parts: str) -> str:
    return hashlib.sha256("|".join(norm(p) for p in parts).encode()).hexdigest()[:16]


def _evidence(pc: PipelineContext, seg: Segment, score: float) -> dict:
    p = pc.settings.processing
    model = getattr(pc.notes.get("provider"), "chat_model", "?")
    return {"source_id": pc.source["source_id"], "source_type": pc.source["source_type"], "source_title": pc.source["title"],
            "location": pc.source["original_location"], "captured_at": pc.source["captured_at"],
            "locator": seg.locator, "extracted_at": datetime.now(UTC).isoformat(timespec="seconds"), "confidence": round(score, 2),
            "processing_version": f"{p.version}/{model}", "excerpt": seg.text[:160]}


def stage_resolve(pc: PipelineContext) -> dict:
    if "facts" not in pc.notes:
        return {"skipped": True}
    s = pc.settings
    vault = Vault(s.vault_dir)
    idx = EntityIndex(vault.scan()[0])
    user_authored = (pc.source["capture_channel"] or "") in USER_AUTHORED_CHANNELS
    thr = s.processing.auto_threshold
    ents: dict[str, dict] = pc.notes["entities"]
    seg_by_id = {sg.id: sg for w in pc.notes["windows"] for sg in w}
    auto: list[dict] = []
    reviews: list[dict] = []
    stats = {"auto_facts": 0, "review": 0, "dropped_uncertain": 0, "duplicates_merged": 0, "supersessions": 0, "conflicts": 0}

    # --- resolve every entity
    refs: dict[str, dict] = {}
    pending_review_entities: dict[str, dict] = {}
    for k, e in ents.items():
        res = idx.resolve(e["name"], e["type"], sorted(e["aliases"]))
        if res.kind == "skip":
            continue                                                   # not an entity worth a question (and no facts are filed under it)
        ref = {"id": res.object_id, "name": e["name"], "type": e["type"], "aliases": sorted(e["aliases"]),
               "domain": pc.notes["classification"].primary_domain}
        refs[k] = ref
        if res.kind == "ambiguous":
            pending_review_entities[k] = {"mention": ref, "candidates": res.candidates}

    def ref_for(name: str) -> tuple[str | None, dict | None]:
        k = norm(name)
        if k in refs:
            return k, refs[k]
        for kk, e in ents.items():
            if k in {norm(a) for a in e["aliases"]} and kk in refs:
                return kk, refs[kk]
        return None, None

    # --- facts -> proposals
    seen_statements: set[str] = set()
    new_entity_facts: dict[str, list[dict]] = {}
    held_for_entity: dict[str, list[dict]] = {}
    provider = _provider(pc)
    for x, w in pc.notes["facts"]:
        k, ref = ref_for(x.entity)
        if ref is None:
            continue
        sk = norm(x.statement)
        if sk in seen_statements:
            continue                    # the same sentence attached to several entities: keep it on the first (entity-centric, no duplicates)
        seen_statements.add(sk)
        seg = seg_by_id[x.segment_id]
        ua = user_authored or x.segment_id == "ctx"
        x.basis = G.calibrate_basis(x.basis, x.statement, seg.text)
        sc = G.score(x.basis, ua)
        fp = {"statement": x.statement.strip(), "basis": x.basis, "confidence": G.confidence_for(x.basis, ua).value,
              "origin": "user_stated" if ua and x.basis == "stated" else "ai_extracted", "effective_from": x.effective_date,
              "evidence": _evidence(pc, seg, sc), "score": sc}
        if k in pending_review_entities:                       # identity unresolved: hold the fact with the entity question
            held_for_entity.setdefault(k, []).append(fp)
            continue
        verdict = G.gate_new_fact(sc, thr, x.basis)
        if verdict.action == "drop":
            stats["dropped_uncertain"] += 1
            continue
        existing = idx.objs.get(ref["id"]) if ref["id"] else None
        relation, old = "new", None
        if existing is not None:
            for old_f in _similar(fp["statement"], existing):
                if norm(old_f.statement) == norm(fp["statement"]):
                    relation, old = "duplicate", old_f
                    break
                j, _ = T.judge_consolidation(provider, existing.title, old_f.statement, fp["statement"],
                                             str(old_f.effective_from or ""), x.effective_date)
                if j is None or j.relation == "unrelated":
                    continue
                relation, old = j.relation, old_f
                if relation in ("supersede", "conflict", "duplicate"):
                    break
        if relation == "duplicate":
            stats["duplicates_merged"] += 1
            auto.append({"op": "add_fact", "entity": ref, "fact": {**fp, "statement": old.statement}})
        elif relation == "conflict":
            stats["conflicts"] += 1
            reviews.append({"kind": "conflict", "title": f"{existing.title}: conflicting information",
                            "summary": f"Existing: {old.statement}\nNew ({pc.source['title']}): {fp['statement']}",
                            "payload": {"object_id": existing.id, "existing_fact_id": old.id, "existing_statement": old.statement,
                                        "new": fp, "entity": ref}, "key": _fp_hash("conflict", existing.id, fp["statement"])})
        elif relation == "supersede":
            g = G.gate_supersession(existing.type, old.origin.value, sc, thr, bool(x.effective_date))
            action = {"op": "supersede", "entity": ref, "old_fact_id": old.id, "fact": fp,
                      "effective_from": x.effective_date, "reason": f"New evidence in {pc.source['title']}"}
            if g.action == "auto":
                stats["supersessions"] += 1
                auto.append(action)
            else:
                kind = "preference_change" if existing.type == "preference" else "supersession"
                reviews.append({"kind": kind, "title": f"{existing.title}: change to '{old.statement[:60]}'",
                                "summary": f"{g.reason}\nOld: {old.statement}\nNew: {fp['statement']}", "payload": action,
                                "key": _fp_hash(kind, existing.id, fp["statement"])})
        else:                                                   # new | update | context_specific
            if relation == "context_specific":
                fp["note"] = "context-specific; coexists with: " + old.statement[:80]
            if existing is not None:
                if verdict.action == "auto":
                    auto.append({"op": "add_fact", "entity": ref, "fact": fp})
                    stats["auto_facts"] += 1
                elif x.basis != "uncertain":
                    reviews.append({"kind": "knowledge_candidate", "title": f"{existing.title}: {fp['statement'][:70]}",
                                    "summary": f"{verdict.reason}. Basis: {x.basis}.", "payload": {"entity": ref, "fact": fp},
                                    "key": _fp_hash("cand", existing.id, fp["statement"])})
            else:
                new_entity_facts.setdefault(k, []).append(fp)

    # --- a travel booking becomes ONE trip (named by destination + month so a hotel and a flight email land on the same trip)
    trip = pc.notes.get("trip")
    if trip is not None:
        from datetime import date as _d

        when = ""
        try:
            sd = _d.fromisoformat(str(trip.start_date)[:10])
            when = f" {sd.strftime('%b %Y')}"
        except (TypeError, ValueError):
            sd = None
        name = f"{trip.destination.strip()} trip{when}"
        res = idx.resolve(name, "trip")
        attrs = {"trip_status": "booked", "start_date": str(trip.start_date)[:10] if sd else None, "end_date": str(trip.end_date)[:10] if trip.end_date else None}
        tref = {"id": res.object_id, "name": name, "type": "trip", "aliases": [], "domain": "travel", "attrs": attrs}
        tfacts = []
        for sg in trip.segments:
            seg = seg_by_id[sg.segment_id]
            tfacts.append({"statement": sg.summary.strip(), "basis": "stated", "confidence": G.confidence_for("stated", user_authored).value,
                           "origin": "ai_extracted", "effective_from": attrs["start_date"], "evidence": _evidence(pc, seg, G.score("stated", user_authored)),
                           "score": G.score("stated", user_authored)})
        fp_key = _fp_hash("trip", name, pc.source["source_id"])
        if res.kind == "exact":
            auto += [{"op": "add_fact", "entity": tref, "fact": f} for f in tfacts]
            stats["auto_facts"] += len(tfacts)
        elif res.kind == "ambiguous":
            reviews.append({"kind": "entity_resolution", "title": f"Is '{name}' an existing trip?",
                            "summary": "Possible matches: " + "; ".join(f"{c['title']} ({c['why']})" for c in res.candidates),
                            "payload": {"mention": tref, "candidates": res.candidates, "facts": tfacts}, "key": fp_key})
        else:
            reviews.append({"kind": "new_entity", "title": f"New trip: {name}",
                            "summary": f"Booking confirmation from {pc.source['title']}: {len(tfacts)} item(s). Approve to create the trip note.",
                            "payload": {"entity": tref, "facts": tfacts}, "key": fp_key})
        for k in [k for k, e in ents.items() if e["type"] in ("event", "trip")]:
            new_entity_facts.pop(k, None)           # the individual flight/hotel "events" are folded into the trip

    # --- brand-new entities
    for k, fps in new_entity_facts.items():
        ref = refs[k]
        if not user_authored and ref["type"] in G.THIRD_PARTY_SKIP_TYPES:
            stats["third_party_skipped"] = stats.get("third_party_skipped", 0) + 1
            continue
        confident = [f for f in fps if G.gate_new_fact(f["score"], thr, f["basis"]).action == "auto"]
        needed = s.processing.min_facts_new_person if ref["type"] == "person" else s.processing.min_facts_new_entity
        if (ref["type"] not in G.REVIEW_FIRST_CREATE or ref["type"] == "person") and len(confident) < needed:
            stats["thin_entities_skipped"] = stats.get("thin_entities_skipped", 0) + 1
            continue                    # not enough substance for a permanent note; the document's own chunks keep the detail searchable
        g = G.gate_new_entity(ref["type"], bool(confident))
        if g.action == "auto":
            for f in confident:
                auto.append({"op": "add_fact", "entity": ref, "fact": f})
                stats["auto_facts"] += 1
        else:
            reviews.append({"kind": "new_entity", "title": f"New {ref['type'].replace('_', ' ')}: {ref['name']}",
                            "summary": f"{g.reason}. {len(fps)} fact(s) from {pc.source['title']}.",
                            "payload": {"entity": ref, "facts": fps}, "key": _fp_hash("new", ref["name"], ref["type"])})
    for k, pe in pending_review_entities.items():
        reviews.append({"kind": "entity_resolution", "title": f"Is '{pe['mention']['name']}' an existing {pe['mention']['type'].replace('_', ' ')}?",
                        "summary": "Possible matches: " + "; ".join(f"{c['title']} ({c['why']})" for c in pe["candidates"]),
                        "payload": {**pe, "facts": held_for_entity.get(k, [])},
                        "key": _fp_hash("resolve", pe["mention"]["name"], pe["mention"]["type"])})

    # --- relationships (both ends must be existing objects or entities that are being created now)
    creatable = {norm(a["entity"]["name"]) for a in auto if a["op"] == "add_fact" and a["entity"]["id"] is None}

    def usable(ref: dict, key: str | None) -> bool:
        return key not in pending_review_entities and (ref["id"] is not None or norm(ref["name"]) in creatable)

    for r, w in pc.notes["rels"]:
        ks, rs = ref_for(r.subject)
        ko, ro = ref_for(r.object)
        if not rs or not ro or ks == ko or not usable(rs, ks) or not usable(ro, ko):
            continue
        r.basis = G.calibrate_basis(r.basis, f"{r.subject} {r.predicate} {r.object}", seg_by_id[r.segment_id].text)
        sc = G.score(r.basis, user_authored)
        if sc < thr or r.basis == "uncertain":
            continue
        auto.append({"op": "relationship", "subject": rs, "object": ro, "type": re.sub(r"\W+", "_", r.predicate.lower()).strip("_") or "related_to",
                     "confidence": G.confidence_for(r.basis, user_authored).value, "evidence": _evidence(pc, seg_by_id[r.segment_id], sc)})
    stats["review"] = len(reviews)
    pc.notes["plan"] = {"auto": auto, "review": reviews, "stats": stats}
    return stats


def stage_write(pc: PipelineContext) -> dict:
    plan = pc.notes.get("plan")
    if plan is None:
        return {"skipped": True}
    s, conn, sid = pc.settings, pc.conn, pc.source["source_id"]
    vault = Vault(s.vault_dir)
    started = datetime.now(UTC).isoformat(timespec="seconds")
    run_id, written = None, {}
    if plan["auto"]:
        idx = EntityIndex(vault.scan()[0])
        with vault.transaction("processor", f"Process source {pc.source['title']} ({sid})") as tx:
            ex = Executor(tx, idx, conn, pc.notes["classification"].primary_domain)
            for a in plan["auto"]:
                ex.apply(a)
            run_id, written = tx.run_id, ex.stats
    queued = 0
    for r in plan["review"]:
        fp = r.pop("key")
        if conn.execute("SELECT 1 FROM review_suppressions WHERE fingerprint=?", (fp,)).fetchone():
            continue
        r["payload"]["fingerprint"] = fp
        review.create_item(conn, r["kind"], r["title"], r["summary"], source_id=sid, run_id=run_id, payload=r["payload"])
        queued += 1
    stats = {**plan["stats"], **written, "review_items_created": queued, "run_id": run_id}
    conn.execute("INSERT INTO processing_runs (run_id, source_id, started_at, finished_at, status, model, stats_json) VALUES (?,?,?,?,?,?,?)",
                 (run_id or f"noop-{sid}-{started}", sid, started, datetime.now(UTC).isoformat(timespec="seconds"), "ok",
                  getattr(pc.notes.get("provider"), "chat_model", None), json.dumps(stats)))
    return stats


def stage_index(pc: PipelineContext) -> dict:
    if not pc.settings.processing.enabled:
        return {"skipped": "processing disabled"}
    from ..search.indexer import Indexer
    from ..search.store import IndexStore

    s = pc.settings
    try:
        provider = get_provider(s)
    except ProviderUnavailable:
        provider = None
    vault = Vault(s.vault_dir) if (s.vault_dir / "_System" / "Schemas").is_dir() else None
    out = Indexer(s, pc.conn, IndexStore(s), provider, vault).sync()
    return {"chunks_changed": out["vault"].get("changed_chunks", 0) + out["sources"].get("changed_chunks", 0),
            "pending_embeddings": out["embeddings"].get("pending", 0)}


def register_all() -> None:
    register_stage("classify", 40, stage_classify)
    register_stage("entities", 50, stage_entities)
    register_stage("facts", 55, stage_facts)
    register_stage("resolve", 60, stage_resolve)
    register_stage("write", 70, stage_write)
    register_stage("index", 90, stage_index)


register_all()
