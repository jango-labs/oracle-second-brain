"""Off-machine mirror (NAS). Copies everything irreplaceable, never deletes anything on the NAS, and VERIFIES what it copied.

Layout on the NAS:  <mirror_dir>/JangoAI-backup/{snapshots,sources,protected,vault,config}/ + MIRROR.json
Protected files are ciphertext; the Keychain key is NOT copied (keep that in your password manager)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from ..config import PathsSettings, Settings
from . import snapshot as B

ROOT_NAME = "JangoAI-backup"


class MirrorUnavailable(RuntimeError):
    pass


def state_path(settings: Settings) -> Path:
    return settings.data_dir / "mirror_state.json"


def last_state(settings: Settings) -> dict | None:
    p = state_path(settings)
    return json.loads(p.read_text()) if p.exists() else None


def _write_state(settings: Settings, st: dict) -> None:
    state_path(settings).write_text(json.dumps(st, indent=1))


def _dev(p: Path) -> int:
    return os.stat(p).st_dev


def ensure_mounted(settings: Settings) -> Path:
    cfg = settings.backup
    if not cfg.mirror_dir:
        raise MirrorUnavailable("no NAS folder configured (backup.mirror_dir in brain.yaml)")
    dest = Path(cfg.mirror_dir).expanduser()
    if not dest.exists() and cfg.mirror_url:     # try to mount with the login stored in your Keychain (no password handled here)
        subprocess.run(["osascript", "-e", f'mount volume "{cfg.mirror_url}"'], capture_output=True, timeout=60)
        for _ in range(20):
            if dest.exists():
                break
            time.sleep(1)
    if not dest.exists():
        raise MirrorUnavailable(f"the NAS folder {dest} is not available (is the NAS on and the share connected?)")
    if cfg.require_mount and _dev(dest) == _dev(settings.root):
        raise MirrorUnavailable(f"{dest} is on the Mac's own disk, not a separate drive; refusing to treat it as the NAS (set backup.require_mount: false to override)")
    return dest


def _rsync(src: Path, dst: Path, excludes: list[str]) -> subprocess.CompletedProcess[str]:
    dst.mkdir(parents=True, exist_ok=True)
    cmd = ["/usr/bin/rsync", "-rlt", "--timeout=900", *[f"--exclude={e}" for e in excludes], f"{src}/", f"{dst}/"]   # no --delete: nothing is ever removed from the NAS
    return subprocess.run(cmd, capture_output=True, text=True)


def _size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def mirror(settings: Settings, fresh_snapshot: bool = True) -> dict:
    dest_root = ensure_mounted(settings) / ROOT_NAME
    started = time.time()
    snap_id = None
    if fresh_snapshot:
        m = B.take_snapshot(settings, "pre-mirror")
        if not B.verify_snapshot(settings, m["id"])["ok"]:
            raise RuntimeError("fresh snapshot failed verification; not mirroring")
        snap_id = m["id"]
    parts = {
        "snapshots": (settings.snapshots_dir, []),
        "sources": (settings.sources_dir, ["inbox/.*", ".*.part"]),
        "protected": (settings.protected_dir, ["*.tmp"]),
        "vault": (settings.vault_dir, [".obsidian/workspace*.json", ".trash"]),
        "config": (settings.config_dir, ["shortcuts"]),            # the Shortcut file embeds a token
    }
    need = sum(_size(s) for s, _ in parts.values())
    dest_root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dest_root).free
    if free < need * 1.1 + 1_000_000:
        raise MirrorUnavailable(f"not enough space on the NAS: need about {need // 1_048_576} MB, {free // 1_048_576} MB free")
    cap = settings.backup.max_gb * 1_000_000_000
    if _size(dest_root) + need > cap:
        raise MirrorUnavailable(f"the NAS backup folder would exceed your {settings.backup.max_gb:g} GB limit (backup.max_gb); raise it or free space")
    errors = []
    for name, (src, ex) in parts.items():
        if not src.exists():
            continue
        r = _rsync(src, dest_root / name, ex)
        if r.returncode != 0:
            errors.append(f"{name}: rsync exit {r.returncode}: {r.stderr.strip()[:200]}")
    if errors:
        st = {"ok": False, "at": datetime.now(UTC).isoformat(timespec="seconds"), "errors": errors}
        _write_state(settings, st)
        raise RuntimeError("mirror incomplete: " + "; ".join(errors))
    v = verify_mirror(settings)
    st = {"ok": v["ok"], "at": datetime.now(UTC).isoformat(timespec="seconds"), "snapshot": snap_id or v.get("snapshot"), "bytes": need,
          "seconds": round(time.time() - started, 1), "verified": v, "dir": str(dest_root)}
    (dest_root / "MIRROR.json").write_text(json.dumps(st, indent=1))
    _write_state(settings, st)
    if not v["ok"]:
        raise RuntimeError(f"mirror copied but verification FAILED: {v['problems'][:3]}")
    return st


def mirror_settings(settings: Settings) -> Settings:
    """A Settings view that reads the snapshots and originals FROM the NAS copy (used to prove a restore works from it)."""
    root = ensure_mounted(settings) / ROOT_NAME
    return settings.model_copy(update={"paths": PathsSettings(snapshots_dir=str(root / "snapshots"), sources_dir=str(root / "sources"),
                                                             models_dir=settings.paths.models_dir)})


def verify_mirror(settings: Settings) -> dict:
    """Re-hash the NAS copy: the newest snapshot's files and every source original against its recorded SHA-256."""
    ms = mirror_settings(settings)
    problems: list[str] = []
    snaps = B.list_snapshots(ms)
    if not snaps:
        return {"ok": False, "problems": ["no snapshots on the NAS"], "snapshot": None, "originals": 0}
    last = snaps[-1]["id"]
    v = B.verify_snapshot(ms, last)
    problems += [f"snapshot {last}: {p}" for p in v["problems"]]
    n = 0
    rec_dir = ms.sources_dir / "records"
    for rec in sorted(rec_dir.glob("src-*.json")) if rec_dir.exists() else []:
        d = json.loads(rec.read_text())
        if not d.get("repo_path"):
            continue                                  # protected tombstone
        p = ms.sources_dir / d["repo_path"]
        n += 1
        if not p.exists():
            problems.append(f"missing original {d['source_id']}")
        elif B._sha(p) != d["content_sha256"]:
            problems.append(f"hash mismatch {d['source_id']}")
    return {"ok": not problems, "problems": problems, "snapshot": last, "originals": n}
