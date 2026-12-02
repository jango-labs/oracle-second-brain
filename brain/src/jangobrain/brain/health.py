"""Brain Health: detect silent deterioration. Everything here is read-only."""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .. import review, services
from ..config import Settings
from ..db import heartbeat, queue
from ..knowledge.vault import Vault
from ..processor.resolve import norm
from ..search.store import IndexStore
from ..sources import SourceRepository

GB = 1024 ** 3


def _age_hours(iso: str | None) -> float | None:
    if not iso:
        return None
    return (datetime.now(UTC) - datetime.fromisoformat(iso)).total_seconds() / 3600


def last_snapshot(settings: Settings) -> dict | None:
    d = settings.snapshots_dir
    mans = sorted(d.glob("*/manifest.json")) if d.exists() else []
    if not mans:
        return None
    m = json.loads(mans[-1].read_text())
    return {"id": mans[-1].parent.name, "created_at": m.get("created_at"), "verified": m.get("verified"), "age_hours": round(_age_hours(m.get("created_at")) or 0, 1)}


def time_machine() -> dict:
    try:
        r = subprocess.run(["tmutil", "latestbackup"], capture_output=True, text=True, timeout=10)
        out = (r.stdout + r.stderr).strip()
        if r.returncode == 0 and out:
            return {"configured": True, "latest": out.splitlines()[-1]}
        return {"configured": False, "note": out[:120] or "no Time Machine destination configured"}
    except Exception as e:  # noqa: BLE001
        return {"configured": False, "note": f"cannot detect: {type(e).__name__}"}


def compute(settings: Settings, conn: sqlite3.Connection, provider=None, vault: Vault | None = None, check_services: bool = True) -> dict:
    issues: list[dict] = []

    def issue(level: str, code: str, msg: str):
        issues.append({"level": level, "code": code, "message": msg})

    out: dict = {"time": datetime.now(UTC).isoformat(timespec="seconds")}
    # ---- services
    svc = {"brain_api": {"state": "ok"}}
    w = heartbeat.status(conn, "brain-worker", settings.worker.heartbeat_stale_after_seconds)
    svc["brain_worker"] = w
    if w["state"] != "ok":
        issue("error", "worker_down", f"background worker is {w['state']}")
    if provider is not None:
        info = provider.info()
        svc["local_model"] = {"reachable": info.get("reachable"), "chat_model": info.get("chat_model"), "embed_model": info.get("embed_model"),
                              "loaded": info.get("loaded", [])}
        if not info.get("reachable"):
            issue("warning", "ollama_down", "local model service is not reachable (AI processing and answers are paused; keyword search still works)")
        else:
            installed = set(info.get("installed", []))
            for m in (info["chat_model"], info["embed_model"]):
                if installed and m not in installed and m + ":latest" not in installed:
                    issue("error", "model_missing", f"configured model {m} is not installed")
    if check_services:
        svc["launchd"] = {n: services.status(d) for n, d in services.definitions(settings).items()}
    out["services"] = svc
    # ---- content
    repo = SourceRepository(settings, conn)
    src_by_state = {r[0]: r[1] for r in conn.execute("SELECT processing_state, COUNT(*) FROM sources GROUP BY processing_state")}
    objs, errors, dupes = (vault.scan() if vault else ({}, [], {}))
    rel_count = sum(len(o.relationships) for o in objs.values())
    out["counts"] = {"sources": sum(src_by_state.values()), "sources_by_state": src_by_state, "knowledge_objects": len(objs),
                     "relationships": rel_count, "facts": sum(len(o.facts) for o in objs.values()),
                     "capture_duplicates_caught": conn.execute("SELECT COUNT(*) FROM capture_events WHERE duplicate=1").fetchone()[0]}
    if errors:
        issue("error", "vault_parse_errors", f"{len(errors)} vault note(s) cannot be parsed: {errors[0][0]}")
    if dupes:
        issue("error", "duplicate_ids", f"{len(dupes)} duplicate object id(s) in the vault")
    # ---- queue
    jc = queue.counts(conn)
    out["jobs"] = jc
    # A failed ingest whose source was later processed successfully (a retry worked) is history, not a problem.
    superseded = conn.execute("""SELECT COUNT(*) FROM jobs j WHERE j.status='failed' AND j.type='ingest.source' AND EXISTS (
        SELECT 1 FROM sources s WHERE s.source_id = json_extract(j.payload_json,'$.source_id') AND s.processing_state='processed')""").fetchone()[0]
    open_failed = jc["failed"] - superseded
    if open_failed > 0:
        issue("warning", "failed_jobs", f"{open_failed} failed job(s); see Operations > failed jobs")
    stuck = conn.execute("SELECT COUNT(*) FROM sources WHERE processing_state IN ('failed','unsupported')").fetchone()[0]
    unprocessed = conn.execute("SELECT COUNT(*) FROM sources WHERE processing_state IN ('captured','processing')").fetchone()[0]
    out["unprocessed_sources"] = unprocessed
    if stuck:
        issue("warning", "sources_need_attention", f"{stuck} source(s) failed or are unsupported")
    # ---- review
    rc = review.counts(conn)
    out["review"] = {"open": sum(rc.values()), "by_kind": rc, "conflicts": rc.get("conflict", 0)}
    # ---- integrity
    problems = repo.verify() if settings.sources_dir.exists() else []
    out["broken_source_references"] = len(problems)
    if problems:
        issue("error", "source_integrity", f"{len(problems)} source original(s) missing or modified (e.g. {problems[0]['source_id']}: {problems[0]['problem']})")
    known = {r[0] for r in conn.execute("SELECT source_id FROM sources")} | set(objs)
    cited_missing = {e.source_id for o in objs.values() for f in o.facts for e in f.evidence} - known
    if cited_missing:
        out["broken_source_references"] += len(cited_missing)
        issue("warning", "dangling_citations", f"{len(cited_missing)} cited source id(s) are not in the repository")
    linked = {o.id for o in objs.values() if o.relationships} | {r.target for o in objs.values() for r in o.relationships}
    orphans = [o.id for o in objs.values() if o.type != "source" and o.id not in linked and not o.facts]
    out["orphaned_knowledge"] = len(orphans)
    names: dict[str, list[str]] = {}
    for o in objs.values():
        if o.type != "source":
            names.setdefault(f"{o.type}:{norm(o.title)}", []).append(o.id)
    pot_dupes = [v for v in names.values() if len(v) > 1]
    out["potential_duplicate_entities"] = len(pot_dupes)
    # ---- index
    try:
        st = IndexStore(settings).stats()
        out["index"] = st
        if vault and st["nodes"] != len(objs):
            issue("warning", "index_stale", f"index knows {st['nodes']} objects but the vault has {len(objs)} (run: jangobrain index sync)")
        if st["chunks"] and st["embedded"] < st["chunks"]:
            issue("warning", "embeddings_pending", f"{st['chunks'] - st['embedded']} chunk(s) await embeddings (keyword search still works)")
        age = _age_hours(st.get("last_sync"))
        if st["chunks"] and age is not None and age > 48:
            issue("warning", "index_old", f"index last synced {age:.0f} h ago")
    except Exception as e:  # noqa: BLE001
        out["index"] = {"error": type(e).__name__}
        issue("error", "index_unreadable", f"index cannot be read: {type(e).__name__}")
    # ---- processing, snapshots, backups, disk
    row = conn.execute("SELECT run_id, finished_at, status, source_id FROM processing_runs ORDER BY finished_at DESC LIMIT 1").fetchone()
    out["last_processing_run"] = dict(row) if row else None
    snap = last_snapshot(settings)
    out["last_snapshot"] = snap
    tested = [m for m in __import__("jangobrain.backup.snapshot", fromlist=["list_snapshots"]).list_snapshots(settings) if m.get("restore_test_ok")]
    out["last_restore_test"] = {"snapshot": tested[-1]["id"], "at": tested[-1]["restore_tested_at"]} if tested else None
    if snap is not None and out["last_restore_test"] is None:
        issue("warning", "restore_untested", "no snapshot has been restore-tested yet; backups are only trusted after a test restore (jangobrain backup restore-test)")
    elif out["last_restore_test"] and (_age_hours(out["last_restore_test"]["at"]) or 0) > 24 * 14:
        issue("warning", "restore_test_old", "the last successful restore test is more than 14 days old")
    if snap is None:
        issue("warning", "no_snapshot", "no snapshot has been taken yet (run: jangobrain backup snapshot)")
    elif snap["age_hours"] > 48:
        issue("warning", "snapshot_old", f"last snapshot is {snap['age_hours']:.0f} h old")
    from ..backup import mirror as _M

    st = _M.last_state(settings)
    out["nas_mirror"] = {"configured": bool(settings.backup.mirror_dir), **({k: st.get(k) for k in ("ok", "at", "snapshot")} if st else {"never": True})}
    if settings.backup.mirror_dir:
        mounted = Path(settings.backup.mirror_dir).expanduser().exists()
        out["nas_mirror"]["mounted"] = mounted
        if not st:
            issue("warning", "mirror_never", "the NAS backup is configured but has not run yet (jangobrain backup mirror)")
        elif not st.get("ok"):
            issue("error", "mirror_failed", "the last NAS backup failed or did not verify")
        elif (_age_hours(st.get("at")) or 0) > 48:
            issue("warning", "mirror_old", f"the last NAS backup was {(_age_hours(st['at']) or 0):.0f} h ago")
        if not mounted:
            issue("warning", "nas_unmounted", "the NAS share is not connected right now")
    pf = settings.data_dir / "mail_poll.json"
    if pf.exists():
        for key, e in json.loads(pf.read_text()).items():
            if e.get("error"):
                issue("warning", "forward_inbox_error", f"cannot read the forwarding mailbox {key}: {e['error']}")
            if e.get("rejected"):
                r = e["rejected"][-1]
                issue("info", "forward_inbox_rejected", f"{len(e['rejected'])} message(s) in {key} were NOT saved (latest: '{r['subject']}' from {r['from']} - {r['reason']})")
    out["time_machine"] = time_machine()
    if not out["time_machine"]["configured"]:
        issue("info", "no_time_machine", "Time Machine is not configured; snapshots are only as safe as this disk")
    disk = shutil.disk_usage(settings.root)
    out["disk"] = {"free_gb": round(disk.free / GB, 1), "total_gb": round(disk.total / GB, 1)}
    if disk.free < 10 * GB:
        issue("error" if disk.free < 4 * GB else "warning", "disk_low", f"only {disk.free / GB:.1f} GB free on the Brain disk")
    ext = settings.sources_dir
    if not ext.exists():
        issue("error", "sources_unavailable", f"source repository path is unavailable: {ext}")
    out["issues"] = issues
    out["status"] = "error" if any(i["level"] == "error" for i in issues) else "degraded" if any(i["level"] == "warning" for i in issues) else "ok"
    return out
