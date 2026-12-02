import logging

from jangobrain.db import queue
from jangobrain.worker.runner import Worker


def test_echo_job_succeeds(settings, conn):
    jid = queue.enqueue(conn, "system.echo", {"a": 1})
    assert Worker(settings).process_one(conn) is True
    row = queue.get(conn, jid)
    assert row["status"] == "succeeded" and '"a": 1' in row["result_json"]


def test_idle_returns_false(settings, conn):
    assert Worker(settings).process_one(conn) is False


def test_failing_job_retries_then_fails_visibly(settings, conn, caplog):
    settings.worker.retry_backoff_seconds = 0
    jid = queue.enqueue(conn, "system.fail", max_attempts=2)
    w = Worker(settings)
    with caplog.at_level(logging.ERROR):
        w.process_one(conn)
        assert queue.get(conn, jid)["status"] == "queued"
        w.process_one(conn)
    row = queue.get(conn, jid)
    assert row["status"] == "failed" and "deliberate failure" in row["last_error"]


def test_unknown_job_type_fails_not_dropped(settings, conn):
    jid = queue.enqueue(conn, "nope", max_attempts=1)
    Worker(settings).process_one(conn)
    row = queue.get(conn, jid)
    assert row["status"] == "failed" and "no handler" in row["last_error"]


def test_housekeeping_jobs_are_scheduled_without_pile_ups(settings, conn):
    w = Worker(settings)
    assert w.schedule(conn, "index.sync") is True
    assert w.schedule(conn, "index.sync") is False                       # one already queued
    assert w.schedule(conn, "inbox.scan") is True and w.schedule(conn, "no.such.job") is False
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE type='index.sync'").fetchone()[0] == 1


def test_scheduled_index_sync_picks_up_notes_edited_outside_the_brain(settings, conn):
    from jangobrain.ai import provider as prov
    from jangobrain.ai.fake import FakeProvider
    from jangobrain.knowledge.vault import Vault
    from jangobrain.search.store import IndexStore
    prov.set_provider_override(FakeProvider())
    try:
        v = Vault.init(settings.vault_dir)
        (settings.vault_dir / "13_Reference" / "Hand written.md").write_text(
            "---\nid: topic-hand-written\ntype: topic\ntitle: Hand written\nstatus: active\n---\n\n# Hand written\n\nZephyrquartz note typed in Obsidian.\n")
        w = Worker(settings)
        w.schedule(conn, "index.sync")
        w.settings.worker.retry_backoff_seconds = 0
        while w.process_one(conn):
            pass
        rows = IndexStore(settings).db.execute("SELECT COUNT(*) FROM chunks WHERE object_id='topic-hand-written'").fetchone()[0]
        assert rows >= 1
    finally:
        prov.set_provider_override(None)


def test_stale_running_jobs_are_recovered_by_the_running_worker_not_only_at_startup(settings, conn):
    import threading
    import time
    from datetime import UTC, datetime, timedelta
    from jangobrain.db import queue
    jid = queue.enqueue(conn, "system.echo", {"x": 1})
    queue.claim_next(conn, "dead-worker")
    conn.execute("UPDATE jobs SET locked_at=? WHERE id=?", ((datetime.now(UTC) - timedelta(hours=1)).isoformat(), jid))
    settings.worker.poll_interval_seconds = 0.05
    w = Worker(settings)
    t = threading.Thread(target=w.run)
    t.start()
    time.sleep(1.5)
    w.stop()
    t.join(timeout=5)
    assert queue.get(conn, jid)["status"] == "succeeded"
