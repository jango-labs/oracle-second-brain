from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime

from .migrations import utcnow


def beat(conn: sqlite3.Connection, service: str, version: str, started_at: str) -> None:
    conn.execute(
        "INSERT INTO service_heartbeats (service, pid, version, beat_at, started_at) VALUES (?,?,?,?,?) "
        "ON CONFLICT(service) DO UPDATE SET pid=excluded.pid, version=excluded.version, "
        "beat_at=excluded.beat_at, started_at=excluded.started_at",
        (service, os.getpid(), version, utcnow(), started_at),
    )


def clear(conn: sqlite3.Connection, service: str) -> None:
    conn.execute("DELETE FROM service_heartbeats WHERE service=?", (service,))


def status(conn: sqlite3.Connection, service: str, stale_after: float) -> dict:
    row = conn.execute("SELECT * FROM service_heartbeats WHERE service=?", (service,)).fetchone()
    if row is None:
        return {"state": "not_running"}
    age = (datetime.now(UTC) - datetime.fromisoformat(row["beat_at"])).total_seconds()
    return {
        "state": "ok" if age <= stale_after else "stale",
        "pid": row["pid"],
        "last_beat_age_seconds": round(age, 1),
        "started_at": row["started_at"],
    }
