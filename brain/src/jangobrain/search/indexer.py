"""Builds and maintains the rebuildable index from the vault (knowledge) and the source repository (documents)."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime

from ..ai.base import AIProvider, ProviderUnavailable
from ..config import Settings
from ..ingest.pipeline import load_normalized
from ..knowledge.models import TemporalState
from ..knowledge.vault import Vault
from .chunking import Chunk, knowledge_chunks, source_chunks
from .store import INDEX_SCHEMA_VERSION, IndexStore

log = logging.getLogger("jangobrain.index")


class Indexer:
    def __init__(self, settings: Settings, conn: sqlite3.Connection, store: IndexStore, provider: AIProvider | None,
                 vault: Vault | None = None):
        self.s, self.conn, self.store, self.provider = settings, conn, store, provider
        self.vault = vault

    # ---- model consistency ----
    def _check_model(self) -> str | None:
        if not self.provider:
            return None
        info = self.provider.info()
        cur = {"embed_model": self.provider.embed_model, "embed_digest": info.get("embed_digest")}
        old_model, old_digest = self.store.meta("embed_model"), self.store.meta("embed_digest")
        if old_model and (old_model != cur["embed_model"] or (old_digest and cur["embed_digest"] and old_digest != cur["embed_digest"])):
            log.warning("embedding model changed; vectors will be rebuilt", extra={"old": old_model, "new": cur["embed_model"]})
            self.store.db.execute("UPDATE chunks SET embedded=0")
            import shutil

            self.store._lance = None
            shutil.rmtree(self.store.lance_dir, ignore_errors=True)
            return "model_changed"
        return None

    # ---- objects ----
    def _titles(self) -> dict[str, str]:
        return {r["id"]: r["title"] for r in self.store.db.execute("SELECT id, title FROM nodes")}

    def build_graph(self) -> dict:
        """Nodes/edges derived from frontmatter relationships, reference fields and evidence citations."""
        if not self.vault:
            return {"nodes": 0, "edges": 0}
        db = self.store.db
        db.execute("DELETE FROM nodes")
        db.execute("DELETE FROM edges")
        objs, _, _ = self.vault.scan()
        for o in objs.values():
            db.execute("INSERT OR REPLACE INTO nodes VALUES (?,?,?,?,?,?)", (o.id, o.type, o.title, o.status, "", json.dumps(o.aliases)))
        for o in objs.values():
            schema = self.vault.registry.get(o.type)
            for r in o.relationships:
                db.execute("INSERT INTO edges VALUES (?,?,?,?,?,?)", (o.id, r.type, r.target, r.state.value, r.confidence.value, "relationship"))
            if schema:
                for name, d in schema.field_defs().items():
                    v = o.attrs.get(name)
                    refs = [v] if d.type == "ref" and v else (v if d.type == "refs" and isinstance(v, list) else [])
                    for t in refs:
                        db.execute("INSERT INTO edges VALUES (?,?,?,?,?,?)", (o.id, name, t, "CURRENT", "EXPLICIT", "ref"))
            for sid in {e.source_id for f in o.facts for e in f.evidence}:
                db.execute("INSERT INTO edges VALUES (?,?,?,?,?,?)", (o.id, "cites", sid, "CURRENT", "EXPLICIT", "cites"))
        return {"nodes": len(objs), "edges": db.execute("SELECT COUNT(*) FROM edges").fetchone()[0]}

    def index_vault(self) -> dict:
        if not self.vault:
            return {"objects": 0}
        objs, errors, _ = self.vault.scan()
        titles = {i: o.title for i, o in objs.items()}
        seen, changed = set(), []
        for o in objs.values():
            chunks = knowledge_chunks(o, titles.get)
            seen.add(o.id)
            changed += self.store.upsert_chunks(chunks)
            self.store.delete_where("object_id", o.id, {c.chunk_id for c in chunks})
        stale = [r[0] for r in self.store.db.execute("SELECT DISTINCT object_id FROM chunks WHERE object_id IS NOT NULL")
                 if r[0] not in seen]
        for oid in stale:
            self.store.delete_where("object_id", oid)
        return {"objects": len(objs), "changed_chunks": len(changed), "removed_objects": len(stale), "parse_errors": len(errors)}

    def index_source(self, source_id: str) -> int:
        row = self.conn.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
        if row is None or row["processing_state"] != "processed" or row["sensitive"]:
            return 0                       # sensitive sources never enter the normal index
        doc = load_normalized(self.s, source_id)
        if doc is None:
            return 0
        chunks = source_chunks(doc, dict(row))
        n = len(self.store.upsert_chunks(chunks))
        self.store.delete_where("source_id", source_id, {c.chunk_id for c in chunks})
        return n

    def index_sources(self) -> dict:
        ids = [r[0] for r in self.conn.execute("SELECT source_id FROM sources WHERE processing_state='processed' AND sensitive=0")]
        n = sum(self.index_source(i) for i in ids)
        indexed = {r[0] for r in self.store.db.execute("SELECT DISTINCT source_id FROM chunks WHERE source_id IS NOT NULL")}
        for gone in indexed - set(ids):
            self.store.delete_where("source_id", gone)
        return {"sources": len(ids), "changed_chunks": n, "removed_sources": len(indexed - set(ids))}

    # ---- embeddings ----
    def embed_pending(self, limit: int = 100000) -> dict:
        if not self.provider:
            return {"embedded": 0, "pending": self.pending()}
        rows = self.store.db.execute("SELECT * FROM chunks WHERE embedded=0 LIMIT ?", (limit,)).fetchall()
        done = 0
        batch = self.s.ai.embed_batch_size * 4
        try:
            for i in range(0, len(rows), batch):
                part = rows[i:i + batch]
                chunks = [Chunk(r["chunk_id"], r["kind"], r["text"], r["title"] or "", r["scope"], r["object_id"], r["object_type"],
                                state=r["state"], source_type=r["source_type"]) for r in part]
                vecs = self.provider.embed([f"{c.title}\n{c.text}" if c.title else c.text for c in chunks], "document")
                self.store.add_vectors(chunks, vecs)
                self.store.set_meta("dim", len(vecs[0]))
                done += len(part)
            info = self.provider.info()
            self.store.set_meta("embed_model", self.provider.embed_model)
            self.store.set_meta("embed_digest", info.get("embed_digest"))
        except ProviderUnavailable as e:
            log.warning("embedding paused: provider unavailable", extra={"error": str(e)[:200]})
            return {"embedded": done, "pending": self.pending(), "degraded": str(e)[:200]}
        return {"embedded": done, "pending": self.pending()}

    def pending(self) -> int:
        return self.store.db.execute("SELECT COUNT(*) FROM chunks WHERE embedded=0").fetchone()[0]

    # ---- orchestration ----
    def sync(self, vectors: bool = True) -> dict:
        out: dict = {"model": self._check_model()}
        out["vault"] = self.index_vault()
        out["sources"] = self.index_sources()
        out["graph"] = self.build_graph()
        out["embeddings"] = self.embed_pending() if vectors else {"skipped": True, "pending": self.pending()}
        self.store.set_meta("last_sync", datetime.now(UTC).isoformat(timespec="seconds"))
        self.store.set_meta("schema_version", INDEX_SCHEMA_VERSION)
        return out

    def rebuild(self, vectors: bool = True) -> dict:
        """Drop all derived index data and rebuild it from the vault and source repository."""
        self.store.reset()
        return self.sync(vectors)
