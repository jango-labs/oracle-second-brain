"""Persistent job queue on SQLite. Jobs are never deleted; failures stay visible."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

from .migrations import utcnow


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds")


def enqueue(
    conn: sqlite3.Connection,
    type: str,
    payload: dict | None = None,
    *,
    priority: int = 100,
    max_attempts: int = 3,
    delay_seconds: float = 0,
) -> int:
    now = utcnow()
    run_after = _iso(datetime.now(UTC) + timedelta(seconds=delay_seconds))
    cur = conn.execute(
        "INSERT INTO jobs (type, payload_json, priority, max_attempts, run_after, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (type, json.dumps(payload or {}), priority, max_attempts, run_after, now),
    )
    return cur.lastrowid


def claim_next(conn: sqlite3.Connection, worker_id: str) -> sqlite3.Row | None:
    """Atomically claim the highest-priority runnable job."""
    now = utcnow()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status='queued' AND run_after <= ? "
            "ORDER BY priority, id LIMIT 1",
            (now,),
        ).fetchone()
        if row is None:
            conn.execute("COMMIT")
            return None
        conn.execute(
            "UPDATE jobs SET status='running', attempts=attempts+1, started_at=?, "
            "locked_by=?, locked_at=? WHERE id=?",
            (now, worker_id, now, row["id"]),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone()


def complete(conn: sqlite3.Connection, job_id: int, result: dict | None = None) -> None:
    conn.execute(
        "UPDATE jobs SET status='succeeded', finished_at=?, locked_by=NULL, locked_at=NULL, "
        "last_error=NULL, result_json=? WHERE id=?",
        (utcnow(), json.dumps(result) if result is not None else None, job_id),
    )


def fail(conn: sqlite3.Connection, job_id: int, error: str, backoff_seconds: float, give_up: bool = False) -> str:
    """Record a failure. Returns 'queued' (will retry) or 'failed' (needs attention)."""
    row = conn.execute("SELECT attempts, max_attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
    now = utcnow()
    if row["attempts"] < row["max_attempts"] and not give_up:
        retry_at = _iso(datetime.now(UTC) + timedelta(seconds=backoff_seconds * row["attempts"]))
        conn.execute(
            "UPDATE jobs SET status='queued', run_after=?, locked_by=NULL, locked_at=NULL, last_error=? "
            "WHERE id=?",
            (retry_at, error[:2000], job_id),
        )
        return "queued"
    conn.execute(
        "UPDATE jobs SET status='failed', finished_at=?, locked_by=NULL, locked_at=NULL, last_error=? "
        "WHERE id=?",
        (now, error[:2000], job_id),
    )
    return "failed"


def recover_stale(conn: sqlite3.Connection, stale_after_seconds: float) -> int:
    """Re-queue jobs whose worker died mid-run (e.g. crash or power loss)."""
    cutoff = _iso(datetime.now(UTC) - timedelta(seconds=stale_after_seconds))
    cur = conn.execute(
        "UPDATE jobs SET status='queued', locked_by=NULL, locked_at=NULL, "
        "last_error='recovered after worker interruption' WHERE status='running' AND locked_at < ?",
        (cutoff,),
    )
    return cur.rowcount


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    out = {"queued": 0, "running": 0, "succeeded": 0, "failed": 0}
    for r in conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"):
        out[r["status"]] = r["n"]
    return out


def get(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
