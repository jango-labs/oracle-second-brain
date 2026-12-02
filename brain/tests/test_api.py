from fastapi.testclient import TestClient

from jangobrain.api.app import create_app
from jangobrain.db import heartbeat, queue
from jangobrain.db.connection import connect


def test_health_degraded_without_worker(settings):
    with TestClient(create_app(settings)) as c:
        r = c.get("/health")
    body = r.json()
    assert r.status_code == 200
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["state"] == "ok"
    assert body["checks"]["worker"]["state"] == "not_running"


def test_health_ok_with_worker_heartbeat(settings):
    with TestClient(create_app(settings)) as c:
        db = connect(settings.db_path)
        heartbeat.beat(db, "brain-worker", "t", "now")
        assert c.get("/health").json()["status"] == "ok"
        jid = queue.enqueue(db, "t", max_attempts=1)
        queue.claim_next(db, "w")
        queue.fail(db, jid, "x", 0)
        body = c.get("/health").json()
        assert body["status"] == "degraded" and body["checks"]["queue"]["failed"] == 1


def test_health_503_when_database_unusable(settings):
    with TestClient(create_app(settings)) as c:
        settings.sqlite_dir.rename(settings.sqlite_dir.parent / "gone")
        settings.sqlite_dir.parent.joinpath("sqlite").write_text("not a dir")
        r = c.get("/health")
    assert r.status_code == 503 and r.json()["status"] == "error"


def test_health_reveals_no_filesystem_paths(settings):
    with TestClient(create_app(settings)) as c:
        assert str(settings.root) not in c.get("/health").text
