"""Review queue ("NEEDS REVIEW"): everything the Brain will not finalize on its own lands here."""
from __future__ import annotations

import json
import sqlite3

from .db.migrations import utcnow


def create_item(conn: sqlite3.Connection, kind: str, title: str, summary: str = "", *, source_id: str | None = None,
                run_id: str | None = None, payload: dict | None = None, dedupe: bool = True) -> int:
    if dedupe:  # one open item per (kind, source, title)
        row = conn.execute("SELECT id FROM review_items WHERE status='open' AND kind=? AND COALESCE(source_id,'')=? AND title=?",
                           (kind, source_id or "", title)).fetchone()
        if row:
            return row["id"]
    cur = conn.execute(
        "INSERT INTO review_items (kind, created_at, title, summary, source_id, run_id, payload_json) VALUES (?,?,?,?,?,?,?)",
        (kind, utcnow(), title, summary, source_id, run_id, json.dumps(payload or {})))
    return cur.lastrowid


def list_items(conn: sqlite3.Connection, status: str | None = "open", kind: str | None = None, limit: int = 200) -> list[dict]:
    q, a = "SELECT * FROM review_items WHERE 1=1", []
    if status:
        q += " AND status=?"
        a.append(status)
    if kind:
        q += " AND kind=?"
        a.append(kind)
    rows = conn.execute(q + " ORDER BY id DESC LIMIT ?", (*a, limit)).fetchall()
    return [{**dict(r), "payload": json.loads(r["payload_json"]),
             "resolution": json.loads(r["resolution_json"]) if r["resolution_json"] else None} for r in rows]


def get_item(conn: sqlite3.Connection, item_id: int) -> dict | None:
    rows = [r for r in list_items(conn, None, limit=10**6) if r["id"] == item_id]
    return rows[0] if rows else None


def resolve(conn: sqlite3.Connection, item_id: int, status: str, resolution: dict | None = None) -> None:
    conn.execute("UPDATE review_items SET status=?, resolved_at=?, resolution_json=? WHERE id=?",
                 (status, utcnow(), json.dumps(resolution or {}), item_id))


def resolve_for_source(conn: sqlite3.Connection, source_id: str, kinds: tuple[str, ...], note: str) -> int:
    marks = ",".join("?" for _ in kinds)
    cur = conn.execute(
        f"UPDATE review_items SET status='resolved', resolved_at=?, resolution_json=? "
        f"WHERE status='open' AND source_id=? AND kind IN ({marks})",
        (utcnow(), json.dumps({"note": note}), source_id, *kinds))
    return cur.rowcount


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {r["kind"]: r["n"] for r in conn.execute(
        "SELECT kind, COUNT(*) AS n FROM review_items WHERE status='open' GROUP BY kind")}
