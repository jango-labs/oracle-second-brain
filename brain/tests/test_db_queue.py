import sqlite3
from datetime import UTC, datetime, timedelta

from jangobrain.db import heartbeat, queue
from jangobrain.db.connection import connect
from jangobrain.db.migrations import MIGRATIONS, migrate, schema_version


def test_migrate_idempotent_and_wal(conn):
    assert schema_version(conn) == len(MIGRATIONS)
    assert migrate(conn) == len(MIGRATIONS)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_priority_then_fifo(conn):
    a = queue.enqueue(conn, "t", priority=100)
    b = queue.enqueue(conn, "t", priority=10)
    c = queue.enqueue(conn, "t", priority=100)
    order = [queue.claim_next(conn, "w")["id"] for _ in range(3)]
    assert order == [b, a, c]
    assert queue.claim_next(conn, "w") is None


def test_delayed_job_not_claimed(conn):
    queue.enqueue(conn, "t", delay_seconds=3600)
    assert queue.claim_next(conn, "w") is None


def test_no_double_claim_across_connections(settings, conn):
    queue.enqueue(conn, "t")
    other = connect(settings.db_path)
    got = [queue.claim_next(conn, "w1"), queue.claim_next(other, "w2")]
    assert sum(g is not None for g in got) == 1


def test_retry_then_terminal_failure_is_visible(conn):
    jid = queue.enqueue(conn, "t", max_attempts=2)
    queue.claim_next(conn, "w")
    assert queue.fail(conn, jid, "e1", backoff_seconds=0) == "queued"
    queue.claim_next(conn, "w")
    assert queue.fail(conn, jid, "e2", backoff_seconds=0) == "failed"
    row = queue.get(conn, jid)
    assert row["status"] == "failed" and row["last_error"] == "e2" and row["attempts"] == 2
    assert queue.counts(conn)["failed"] == 1


def test_stale_running_job_recovered(conn):
    jid = queue.enqueue(conn, "t")
    queue.claim_next(conn, "dead-worker")
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    conn.execute("UPDATE jobs SET locked_at=? WHERE id=?", (old, jid))
    assert queue.recover_stale(conn, 900) == 1
    assert queue.get(conn, jid)["status"] == "queued"


def test_heartbeat_states(conn):
    assert heartbeat.status(conn, "w", 30)["state"] == "not_running"
    heartbeat.beat(conn, "w", "0", "now")
    assert heartbeat.status(conn, "w", 30)["state"] == "ok"
    conn.execute("UPDATE service_heartbeats SET beat_at=?", ((datetime.now(UTC) - timedelta(minutes=5)).isoformat(),))
    assert heartbeat.status(conn, "w", 30)["state"] == "stale"
    heartbeat.clear(conn, "w")
    assert heartbeat.status(conn, "w", 30)["state"] == "not_running"
