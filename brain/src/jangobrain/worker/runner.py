from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
import uuid

from .. import __version__
from ..config import Settings
from ..db import heartbeat, queue
from ..db.connection import connect
from ..db.migrations import migrate, utcnow
from .handlers import FAILURE_HOOKS, HANDLERS, JobContext, NoRetry, load_all_handlers

log = logging.getLogger("jangobrain.worker")
SERVICE = "brain-worker"


class Worker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.worker_id = f"{os.uname().nodename}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.stop_event = threading.Event()
        load_all_handlers()

    def stop(self, *_: object) -> None:
        log.info("worker stop requested", extra={"worker_id": self.worker_id})
        self.stop_event.set()

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)

    def process_one(self, conn) -> bool:
        """Claim and run one job. Returns True if a job was handled."""
        job = queue.claim_next(conn, self.worker_id)
        if job is None:
            return False
        jid, jtype = job["id"], job["type"]
        log.info("job started", extra={"job_id": jid, "job_type": jtype, "attempt": job["attempts"]})
        handler = HANDLERS.get(jtype)
        payload = json.loads(job["payload_json"])
        try:
            if handler is None:
                raise LookupError(f"no handler registered for job type {jtype!r}")
            result = handler(
                JobContext(self.settings, conn, jid, job["attempts"], job["max_attempts"]), payload)
            queue.complete(conn, jid, result)
            log.info("job succeeded", extra={"job_id": jid, "job_type": jtype})
        except Exception as e:  # noqa: BLE001 - every failure must be recorded, never dropped
            outcome = queue.fail(conn, jid, f"{type(e).__name__}: {e}", self.settings.worker.retry_backoff_seconds,
                                 give_up=isinstance(e, NoRetry))
            log.error(
                "job failed",
                exc_info=True,
                extra={"job_id": jid, "job_type": jtype, "next_status": outcome},
            )
            if outcome == "failed" and jtype in FAILURE_HOOKS:
                try:
                    FAILURE_HOOKS[jtype](JobContext(self.settings, conn, jid, job["attempts"], job["max_attempts"]),
                                         payload, f"{type(e).__name__}: {e}")
                except Exception:  # noqa: BLE001
                    log.error("failure hook crashed", exc_info=True, extra={"job_id": jid})
        return True

    def schedule(self, conn, jtype: str) -> bool:
        """Enqueue a recurring housekeeping job unless one is already waiting or running (no pile-ups)."""
        if jtype not in HANDLERS:
            return False
        if jtype == "email.poll" and not any(a.capture_mailbox for a in self.settings.connectors.email):
            return False                                   # nothing configured: never touch the network
        if conn.execute("SELECT 1 FROM jobs WHERE type=? AND status IN ('queued','running')", (jtype,)).fetchone():
            return False
        queue.enqueue(conn, jtype, priority=200)
        return True

    def run(self) -> None:
        cfg = self.settings.worker
        self.settings.ensure_runtime_dirs()
        load_all_handlers()
        conn = connect(self.settings.db_path)
        migrate(conn)
        started = utcnow()
        log.info("worker started", extra={"worker_id": self.worker_id, "version": __version__})
        recovered = queue.recover_stale(conn, cfg.stale_job_seconds)
        if recovered:
            log.warning("recovered stale jobs", extra={"count": recovered})
        last_recover = 0.0

        def beat_loop() -> None:
            # A long job (many local-model calls) must not make the worker look dead: beat from a separate thread and connection.
            bconn = connect(self.settings.db_path)
            try:
                while not self.stop_event.is_set():
                    try:
                        heartbeat.beat(bconn, SERVICE, __version__, started)
                    except Exception:  # noqa: BLE001
                        log.warning("heartbeat failed", exc_info=True)
                    self.stop_event.wait(cfg.heartbeat_interval_seconds)
            finally:
                bconn.close()

        beater = threading.Thread(target=beat_loop, name="heartbeat", daemon=True)
        beater.start()
        last_sched = {t: time.monotonic() for t in ("inbox.scan", "index.sync", "email.poll")}
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now - last_recover >= 60:                 # jobs orphaned by a crash/restart come back without waiting for the next restart
                    last_recover = now
                    n = queue.recover_stale(conn, cfg.stale_job_seconds)
                    if n:
                        log.warning("recovered stale jobs", extra={"count": n})
                for jtype, every in (("inbox.scan", cfg.inbox_scan_interval_seconds), ("index.sync", cfg.index_sync_interval_seconds),
                                     ("email.poll", cfg.mail_poll_interval_seconds)):
                    if now - last_sched.get(jtype, 0.0) >= every:
                        last_sched[jtype] = now
                        self.schedule(conn, jtype)
                if not self.process_one(conn):
                    self.stop_event.wait(cfg.poll_interval_seconds)
        finally:
            self.stop_event.set()
            beater.join(timeout=5)
            heartbeat.clear(conn, SERVICE)
            conn.close()
            log.info("worker stopped", extra={"worker_id": self.worker_id})
