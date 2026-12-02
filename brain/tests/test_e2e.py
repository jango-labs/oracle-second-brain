"""Starts the real API and worker as separate processes against a throwaway root."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

pytestmark = pytest.mark.e2e


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(port):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
        return json.loads(r.read())


def _wait(pred, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = pred()
            if v:
                return v
        except Exception:
            pass
        time.sleep(0.2)
    raise AssertionError("timed out")


def test_api_and_worker_start_process_jobs_and_stop_cleanly(tmp_path):
    port = _free_port()
    env = {**os.environ, "JANGO_ROOT": str(tmp_path / "J"), "JANGO_API_PORT": str(port)}
    run = lambda *a: subprocess.Popen([sys.executable, "-m", "jangobrain.cli", *a], env=env,  # noqa: E731
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert subprocess.run([sys.executable, "-m", "jangobrain.cli", "init"], env=env).returncode == 0
    api, worker = run("serve"), run("worker")
    try:
        _wait(lambda: _get(port)["checks"]["worker"]["state"] == "ok")
        assert _get(port)["status"] == "ok"
        subprocess.run([sys.executable, "-m", "jangobrain.cli", "enqueue", "system.echo", "--payload", '{"x":1}'],
                       env=env, check=True, capture_output=True)
        _wait(lambda: _get(port)["checks"]["queue"]["succeeded"] == 1)
    finally:
        for p in (api, worker):
            p.send_signal(signal.SIGTERM)
        codes = [p.wait(timeout=15) for p in (api, worker)]
    # uvicorn finishes graceful shutdown, then re-raises SIGTERM (exit -15); the worker exits 0.
    assert codes[0] in (0, -signal.SIGTERM) and codes[1] == 0
    assert '"event": "api stopped"' in (tmp_path / "J" / "logs" / "brain-api.log").read_text()
    assert '"event": "worker stopped"' in (tmp_path / "J" / "logs" / "brain-worker.log").read_text()
    assert (tmp_path / "J" / "logs" / "brain-api.log").stat().st_size > 0
    assert (tmp_path / "J" / "logs" / "brain-worker.log").stat().st_size > 0
    # worker removed its heartbeat on clean shutdown
    from jangobrain.db.connection import connect
    c = connect(tmp_path / "J" / "brain" / "data" / "sqlite" / "brain.db")
    assert c.execute("SELECT COUNT(*) FROM service_heartbeats").fetchone()[0] == 0
