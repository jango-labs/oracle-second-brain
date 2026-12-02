"""Applies a human decision on a review item. Every approval is a normal vault Transaction (run id, change record, git commit)."""
from __future__ import annotations

import json
from datetime import date

from .. import review
from ..config import Settings
from ..db.migrations import utcnow
from ..knowledge.vault import Vault
from .executor import Executor
from .resolve import EntityIndex, compatible, norm


class DecisionError(ValueError):
    pass


def _suppress(conn, payload: dict, item_id: int) -> None:
    fp = payload.get("fingerprint")
    if fp:
        conn.execute("INSERT OR IGNORE INTO review_suppressions (fingerprint, created_at, item_id) VALUES (?,?,?)", (fp, utcnow(), item_id))


def _move_to_protected(settings: Settings, conn, item: dict, decision: dict) -> dict:
    """Encrypt into Protected, VERIFY by decrypting and comparing, then remove the plaintext copy from the source repository
    (inside ~/JangoAI only). Requires the user's explicit decision."""
    import hashlib
    from pathlib import Path

    from ..ingest.extractors import extract
    from ..protected.store import CATEGORIES, ProtectedStore
    from ..secrets import default_secret_store
    from ..sources import SourceRepository

    cat = decision.get("category")
    if cat not in CATEGORIES:
        raise DecisionError(f"category must be one of {CATEGORIES}")
    sid = item["source_id"]
    repo = SourceRepository(settings, conn)
    row = repo.get(sid)
    if row is None:
        raise DecisionError("source no longer exists")
    store = ProtectedStore(settings, decision.get("_secrets") or default_secret_store())
    orig = repo.original_path(sid)
    doc = extract(orig, settings)
    rec = store.add(cat, row["title"], "\n\n".join(s.text for s in doc.segments), original=orig, locators=[s.locator for s in doc.segments])
    if hashlib.sha256(store.read_original(cat, rec["id"])).hexdigest() != row["content_sha256"]:
        raise DecisionError("verification failed: encrypted copy does not match the original; nothing was removed")
    orig.chmod(0o644)
    orig.unlink()
    for p in (repo.records / f"{sid}.json", settings.data_dir / "normalized" / f"{sid}.json"):
        p.unlink(missing_ok=True)
    conn.execute("UPDATE sources SET processing_state='protected', repo_path='', title=?, user_context=NULL, last_error=NULL WHERE source_id=?",
                 (f"[protected {cat}]", sid))                      # tombstone keeps the hash so re-captures are detected as duplicates
    from ..search.indexer import Indexer  # noqa: F401 - index is cleaned lazily by the next sync
    from ..search.store import IndexStore

    IndexStore(settings).delete_where("source_id", sid)
    review.resolve(conn, item["id"], "approved", {"action": "move_to_protected", "category": cat, "protected_id": rec["id"]})
    return {"status": "approved", "protected_id": rec["id"], "category": cat}


def decide(settings: Settings, conn, item_id: int, decision: dict) -> dict:
    """decision = {"action": "approve"|"reject"|..., ...kind-specific options}. Returns the resolution record."""
    item = review.get_item(conn, item_id)
    if item is None:
        raise DecisionError("no such review item")
    if item["status"] != "open":
        raise DecisionError(f"item is already {item['status']}")
    kind, payload, action = item["kind"], item["payload"], decision.get("action")
    if action == "reject" or action == "keep_existing":
        _suppress(conn, payload, item_id)
        review.resolve(conn, item_id, "rejected", {"action": action})
        return {"status": "rejected"}

    if kind in ("ingest_failed", "unsupported_format", "capture_failed", "transcript_unavailable") and action in ("dismiss", "retry"):
        if action == "retry" and kind == "capture_failed":
            from ..db import queue
            pl = item["payload"]
            queue.enqueue(conn, "web.capture", {"url": pl["url"], "user_context": pl.get("user_context"), "channel": "retry"})
        review.resolve(conn, item_id, "resolved", {"action": action})
        return {"status": "resolved"}
    if kind == "sensitive_content" and action == "move_to_protected":
        return _move_to_protected(settings, conn, item, decision)
    if kind == "sensitive_content" and action in ("keep", "reject"):
        review.resolve(conn, item_id, "rejected", {"action": "keep_in_sources_unanalysed"})
        return {"status": "rejected"}
    if kind == "agent_action" and action == "approve":
        # No executor is connected: approval records the user's intent only. External actions stay out of scope until a connector exists.
        review.resolve(conn, item_id, "approved", {"action": "approve", "executed": False, "note": "recorded; no external action is performed by the Brain"})
        return {"status": "approved", "executed": False}
    actions: list[dict] = []
    if kind == "knowledge_candidate" and action == "approve":
        actions = [{"op": "add_fact", "entity": payload["entity"], "fact": payload["fact"]}]
    elif kind == "new_entity" and action == "approve":
        ent = {**payload["entity"], **{k: v for k, v in decision.get("entity", {}).items() if k in ("name", "type", "aliases")}}
        # the same thing may have been approved from another source in the meantime (e.g. hotel + flight emails for one trip): join it, don't duplicate
        known = EntityIndex(Vault(settings.vault_dir).scan()[0]).resolve(ent["name"], ent["type"], ent.get("aliases"))
        if known.kind == "exact":
            ent = {**ent, "id": known.object_id}
        actions = [{"op": "add_fact", "entity": ent, "fact": f} for f in payload["facts"]]
    elif kind == "entity_resolution" and action in ("merge", "create_new"):
        ent = dict(payload["mention"])
        if action == "merge":
            target = decision.get("merge_into")
            if target not in {c["id"] for c in payload["candidates"]}:
                # the vault moves on after an item is queued (a better match may have been created since): any existing note of a compatible type is valid
                objs = Vault(settings.vault_dir).scan()[0]
                if target not in objs or not compatible(objs[target].type, ent["type"]):
                    raise DecisionError("merge_into must be an existing note of the same kind")
            ent["id"] = target
        else:
            ent["id"] = None
        actions = [{"op": "add_fact", "entity": ent, "fact": f} for f in payload["facts"]]
    elif kind == "conflict" and action in ("replace", "both_context", "mark_conflicting"):
        new = dict(payload["new"])
        ent = {**payload["entity"], "id": payload["object_id"]}
        if action == "replace":
            actions = [{"op": "supersede", "entity": ent, "old_fact_id": payload["existing_fact_id"], "fact": new,
                        "effective_from": decision.get("effective_from") or new.get("effective_from") or date.today().isoformat(),
                        "reason": "Resolved by user review"}]
        elif action == "both_context":
            actions = [{"op": "add_fact", "entity": ent, "fact": {**new, "note": decision.get("note") or "context-specific (user reviewed)"}}]
        else:
            actions = [{"op": "add_fact", "entity": ent, "fact": {**new, "confidence": "CONFLICTING"}}]
    elif kind in ("supersession", "preference_change") and action == "approve":
        actions = [{**payload, "effective_from": decision.get("effective_from") or payload.get("effective_from") or date.today().isoformat()}]
    else:
        raise DecisionError(f"decision '{action}' is not valid for review kind '{kind}'")

    vault = Vault(settings.vault_dir)
    idx = EntityIndex(vault.scan()[0])
    with vault.transaction(f"review:{kind}", f"User decision '{action}' on review item {item_id}: {item['title'][:80]}") as tx:
        ex = Executor(tx, idx, conn, (payload.get("entity") or payload.get("mention") or {}).get("domain"))
        for a in actions:
            ex.apply(a)
        if kind == "entity_resolution" and action == "merge":
            # remember the answer: the mention's name (and aliases) become aliases of the note, so the same name is never asked about again
            target = tx.get(decision["merge_into"])
            mention = payload["mention"]
            for nm in (mention["name"], *mention.get("aliases", [])):
                if norm(nm) != norm(target.title) and norm(nm) not in {norm(a) for a in target.aliases}:
                    target.aliases.append(nm)
            tx.touch(target)
        run_id = tx.run_id
    res = {"action": action, "run_id": run_id, "stats": ex.stats}
    review.resolve(conn, item_id, "approved", res)
    return {"status": "approved", **res}


def auto_resolve_open(settings: Settings, conn) -> dict:
    """Re-check open "Is X an existing ...?" questions against what the Brain knows NOW (new notes, new aliases, better matching rules) and
    answer the ones that have become obvious: one exact match -> merge into it; a bare surname/first name -> ignore."""
    out = {"merged": 0, "ignored": 0}
    items = [i for i in review.list_items(conn, "open", "entity_resolution")]
    if not items:
        return out
    idx = EntityIndex(Vault(settings.vault_dir).scan()[0])
    for it in items:
        m = it["payload"]["mention"]
        try:
            r = idx.resolve(m["name"], m["type"], m.get("aliases"))
            if r.kind == "exact" and r.object_id:
                decide(settings, conn, it["id"], {"action": "merge", "merge_into": r.object_id})
                out["merged"] += 1
            elif r.kind == "skip":
                decide(settings, conn, it["id"], {"action": "reject"})
                out["ignored"] += 1
            elif r.kind == "new":
                decide(settings, conn, it["id"], {"action": "create_new"})            # nothing similar is left to be confused with
                out["created"] = out.get("created", 0) + 1
        except Exception:  # noqa: BLE001 - leave it for the user
            continue
    return out
