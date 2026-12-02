"""Conversation storage (SQLite, separate file). Conversation history is NOT durable knowledge until promoted.
Temporary Chat never touches this store."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime

from ..config import Settings

DDL = """
CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, title TEXT, created_at TEXT, updated_at TEXT, promoted_at TEXT,
  promoted_source_id TEXT);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT, content TEXT, evidence_json TEXT, meta_json TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_msgs_conv ON messages(conversation_id, id);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ConversationStore:
    def __init__(self, settings: Settings):
        path = settings.sqlite_dir / "conversations.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(DDL)

    def create(self, title: str = "New conversation") -> str:
        cid = "conv-" + uuid.uuid4().hex[:12]
        self.db.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)", (cid, title, _now(), _now()))
        return cid

    def add(self, cid: str, role: str, content: str, evidence: list | None = None, meta: dict | None = None) -> int:
        cur = self.db.execute("INSERT INTO messages (conversation_id, role, content, evidence_json, meta_json, created_at) VALUES (?,?,?,?,?,?)",
                              (cid, role, content, json.dumps(evidence or []), json.dumps(meta or {}), _now()))
        self.db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (_now(), cid))
        return cur.lastrowid

    def list(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM conversations ORDER BY updated_at DESC LIMIT ?", (limit,))]

    def get(self, cid: str) -> dict | None:
        c = self.db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        if c is None:
            return None
        msgs = [{**dict(m), "evidence": json.loads(m["evidence_json"]), "meta": json.loads(m["meta_json"])}
                for m in self.db.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (cid,))]
        return {**dict(c), "messages": msgs}

    def rename(self, cid: str, title: str) -> None:
        self.db.execute("UPDATE conversations SET title=? WHERE id=?", (title[:120], cid))

    def delete(self, cid: str) -> None:
        self.db.execute("DELETE FROM conversations WHERE id=?", (cid,))

    def mark_promoted(self, cid: str, source_id: str) -> None:
        self.db.execute("UPDATE conversations SET promoted_at=?, promoted_source_id=? WHERE id=?", (_now(), source_id, cid))

    def counts(self) -> dict:
        return {"conversations": self.db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0],
                "messages": self.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]}
