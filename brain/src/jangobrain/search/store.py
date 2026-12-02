"""Rebuildable index: SQLite (FTS5 keyword + chunk metadata + graph) and LanceDB (vectors). Nothing here is the source of truth."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict
from pathlib import Path

import lancedb
import pyarrow as pa

from ..config import Settings
from .chunking import Chunk

INDEX_SCHEMA_VERSION = 1
TABLE = "chunks"

DDL = """
CREATE TABLE IF NOT EXISTS chunks (
  rowid INTEGER PRIMARY KEY AUTOINCREMENT, chunk_id TEXT UNIQUE NOT NULL, kind TEXT, scope TEXT, object_id TEXT, object_type TEXT,
  fact_id TEXT, state TEXT, confidence TEXT, effective_from TEXT, effective_to TEXT, source_ids TEXT, source_id TEXT,
  source_type TEXT, locator TEXT, section TEXT, url TEXT, captured_at TEXT, updated_at TEXT, title TEXT, text TEXT NOT NULL,
  text_hash TEXT NOT NULL, meta TEXT, embedded INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_chunks_object ON chunks(object_id);
CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(title, text, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS nodes (id TEXT PRIMARY KEY, type TEXT, title TEXT, status TEXT, path TEXT, aliases TEXT);
CREATE TABLE IF NOT EXISTS edges (src TEXT, rel TEXT, dst TEXT, state TEXT, confidence TEXT, kind TEXT);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def fts_query(q: str) -> str:
    """Safe FTS5 query: OR of quoted prefix terms (user text is never passed raw)."""
    terms = [t for t in re.findall(r"[A-Za-z0-9/]+", q.lower()) if len(t) > 1]
    stop = {"the", "and", "for", "what", "which", "when", "where", "who", "how", "why", "did", "does", "are", "was", "were", "my",
            "me", "i", "of", "to", "in", "on", "is", "it", "a", "an", "do", "about", "with", "that", "this"}
    terms = [t for t in terms if t not in stop] or terms
    return " OR ".join(f'"{t}"*' if len(t) > 3 else f'"{t}"' for t in terms[:24])


class IndexStore:
    def __init__(self, settings: Settings, directory: Path | None = None):
        self.dir = directory or settings.index_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.dir / "index.db", isolation_level=None, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(DDL)
        self.lance_dir = self.dir / "lancedb"
        self._lance = None

    # ---- metadata ----
    def meta(self, key: str, default=None):
        r = self.db.execute("SELECT value FROM index_meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_meta(self, key: str, value) -> None:
        self.db.execute("INSERT INTO index_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, json.dumps(value)))

    def reset(self) -> None:
        """Drop everything derived. Safe: all of it is rebuildable from the vault and the source repository."""
        for t in ("chunks", "chunks_fts", "nodes", "edges", "index_meta"):
            self.db.execute(f"DROP TABLE IF EXISTS {t}")
        self.db.executescript(DDL)
        self._lance = None
        if self.lance_dir.exists():
            import shutil

            shutil.rmtree(self.lance_dir)

    # ---- lance ----
    def lance(self):
        if self._lance is None:
            self._lance = lancedb.connect(str(self.lance_dir))
        return self._lance

    def _table(self, dim: int | None = None):
        db = self.lance()
        names = db.list_tables().tables if hasattr(db.list_tables(), "tables") else db.list_tables()
        if TABLE in names:
            return db.open_table(TABLE)
        if dim is None:
            return None
        schema = pa.schema([pa.field("chunk_id", pa.string()), pa.field("kind", pa.string()), pa.field("scope", pa.string()),
                            pa.field("object_type", pa.string()), pa.field("state", pa.string()),
                            pa.field("source_type", pa.string()), pa.field("vector", pa.list_(pa.float32(), dim))])
        return db.create_table(TABLE, schema=schema)

    # ---- writes ----
    def upsert_chunks(self, chunks: list[Chunk]) -> list[Chunk]:
        """Insert/replace chunk rows (+FTS). Returns chunks whose text changed (these need new embeddings)."""
        changed = []
        for c in chunks:
            row = self.db.execute("SELECT rowid, text_hash FROM chunks WHERE chunk_id=?", (c.chunk_id,)).fetchone()
            if row and row["text_hash"] == c.text_hash:
                old = self.db.execute("SELECT scope, object_type, kind, state FROM chunks WHERE chunk_id=?", (c.chunk_id,)).fetchone()
                stale_vec = tuple(old) != (c.scope, c.object_type, c.kind, c.state)   # metadata mirrored in the vector table
                self.db.execute("UPDATE chunks SET scope=?, object_type=?, kind=?, state=?, confidence=?, effective_to=?, source_ids=?, "
                                "meta=?, updated_at=?, title=?, embedded=CASE WHEN ? THEN 0 ELSE embedded END WHERE chunk_id=?",
                                (c.scope, c.object_type, c.kind, c.state, c.confidence, c.effective_to, json.dumps(c.source_ids),
                                 json.dumps(c.meta), c.updated_at, c.title, stale_vec, c.chunk_id))
                continue
            vals = (c.chunk_id, c.kind, c.scope, c.object_id, c.object_type, c.fact_id, c.state, c.confidence, c.effective_from,
                    c.effective_to, json.dumps(c.source_ids), c.source_id, c.source_type, c.locator, c.section, c.url, c.captured_at,
                    c.updated_at, c.title, c.text, c.text_hash, json.dumps(c.meta))
            if row:
                self.db.execute("DELETE FROM chunks_fts WHERE rowid=?", (row["rowid"],))
                self.db.execute("DELETE FROM chunks WHERE rowid=?", (row["rowid"],))
            cur = self.db.execute(
                "INSERT INTO chunks (chunk_id,kind,scope,object_id,object_type,fact_id,state,confidence,effective_from,effective_to,"
                "source_ids,source_id,source_type,locator,section,url,captured_at,updated_at,title,text,text_hash,meta) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals)
            self.db.execute("INSERT INTO chunks_fts(rowid, title, text) VALUES (?,?,?)", (cur.lastrowid, c.title, c.text))
            changed.append(c)
        return changed

    def delete_where(self, column: str, value: str, keep_ids: set[str] | None = None) -> int:
        """Remove chunks (all rows for an object/source) except those in keep_ids. Returns removed count."""
        assert column in ("object_id", "source_id")
        rows = self.db.execute(f"SELECT rowid, chunk_id FROM chunks WHERE {column}=?", (value,)).fetchall()
        gone = [r for r in rows if not keep_ids or r["chunk_id"] not in keep_ids]
        for r in gone:
            self.db.execute("DELETE FROM chunks_fts WHERE rowid=?", (r["rowid"],))
            self.db.execute("DELETE FROM chunks WHERE rowid=?", (r["rowid"],))
        t = self._table()
        if t is not None and gone:
            ids = ",".join("'" + r["chunk_id"].replace("'", "''") + "'" for r in gone)
            t.delete(f"chunk_id IN ({ids})")
        return len(gone)

    def add_vectors(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        if not chunks:
            return
        t = self._table(len(vectors[0]))
        ids = ",".join("'" + c.chunk_id.replace("'", "''") + "'" for c in chunks)
        t.delete(f"chunk_id IN ({ids})")
        t.add([{"chunk_id": c.chunk_id, "kind": c.kind, "scope": c.scope, "object_type": c.object_type or "",
                "state": c.state or "", "source_type": c.source_type or "", "vector": [float(x) for x in v]}
               for c, v in zip(chunks, vectors)])
        self.db.executemany("UPDATE chunks SET embedded=1 WHERE chunk_id=?", [(c.chunk_id,) for c in chunks])

    # ---- reads ----
    def keyword(self, q: str, k: int, where: str = "", args: tuple = ()) -> list[sqlite3.Row]:
        fq = fts_query(q)
        if not fq:
            return []
        sql = ("SELECT c.*, bm25(chunks_fts, 4.0, 1.0) AS score FROM chunks_fts JOIN chunks c ON c.rowid = chunks_fts.rowid "
               f"WHERE chunks_fts MATCH ? {('AND ' + where) if where else ''} ORDER BY score LIMIT ?")
        return self.db.execute(sql, (fq, *args, k)).fetchall()

    def semantic(self, vec: list[float], k: int, where: str | None = None) -> list[tuple[str, float]]:
        t = self._table()
        if t is None:
            return []
        q = t.search(vec).metric("cosine")
        if where:
            q = q.where(where, prefilter=True)
        return [(r["chunk_id"], float(r["_distance"])) for r in q.limit(k).to_list()]

    def chunks_by_ids(self, ids: list[str]) -> dict[str, sqlite3.Row]:
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        return {r["chunk_id"]: r for r in self.db.execute(f"SELECT * FROM chunks WHERE chunk_id IN ({marks})", ids)}

    def stats(self) -> dict:
        one = lambda q: self.db.execute(q).fetchone()[0]  # noqa: E731
        return {"chunks": one("SELECT COUNT(*) FROM chunks"), "embedded": one("SELECT COUNT(*) FROM chunks WHERE embedded=1"),
                "nodes": one("SELECT COUNT(*) FROM nodes"), "edges": one("SELECT COUNT(*) FROM edges"),
                "by_kind": {r[0]: r[1] for r in self.db.execute("SELECT kind, COUNT(*) FROM chunks GROUP BY kind")},
                "embed_model": self.meta("embed_model"), "embed_digest": self.meta("embed_digest"), "dim": self.meta("dim"),
                "last_sync": self.meta("last_sync"), "schema_version": INDEX_SCHEMA_VERSION}
