"""Snapshots, verification and restore. A snapshot is only trusted after verify() (hashes, DB integrity, git bundle) and
restore_test() (actually rebuilding a working Brain in a scratch directory). Rebuildable data (indexes, normalized text, logs) is excluded."""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from .. import __version__
from ..config import Settings, load_settings
from ..db.migrations import schema_version

VAULT_NAME = "Personal-Brain"


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=Jango Brain", "-c", "user.email=brain@localhost", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, timeout=300)


def _sqlite_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)                       # consistent even while the API/worker are writing (WAL aware)
    finally:
        d.close()
        s.close()


def _tar(dst: Path, base: Path, paths: list[Path]) -> None:
    with tarfile.open(dst, "w:gz") as t:
        for p in paths:
            if p.exists():
                t.add(p, arcname=str(p.relative_to(base)))


def take_snapshot(settings: Settings, label: str = "scheduled", originals: str = "manifest") -> dict:
    """originals: 'manifest' (hash list only) | 'clone' (APFS copy-on-write clone: instant and free until a file changes)."""
    base = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    sid, n = base, 1
    while (settings.snapshots_dir / sid).exists():          # two snapshots in the same second must never collide
        n += 1
        sid = f"{base}-{n}"
    root = settings.snapshots_dir / sid
    root.mkdir(parents=True)
    files: dict[str, dict] = {}
    notes: list[str] = []

    def add(p: Path):
        files[str(p.relative_to(root))] = {"sha256": _sha(p), "size": p.stat().st_size}

    # 1. databases
    for name in ("brain.db", "conversations.db"):
        src = settings.sqlite_dir / name
        if src.exists():
            _sqlite_copy(src, root / "sqlite" / name)
            add(root / "sqlite" / name)
    # 2. durable knowledge: commit pending edits (e.g. made in Obsidian) so history is complete, then bundle all history
    vault_head = None
    if (settings.vault_dir / ".git").exists():
        if _git(settings.vault_dir, "status", "--porcelain").stdout.strip():
            _git(settings.vault_dir, "add", "-A")
            _git(settings.vault_dir, "commit", "-q", "-m", f"snapshot {sid}: capture working-tree changes")
        b = _git(settings.vault_dir, "bundle", "create", str(root / "vault.bundle"), "--all")
        if b.returncode != 0:
            raise RuntimeError(f"vault bundle failed: {b.stderr.strip()}")
        add(root / "vault.bundle")
        vault_head = _git(settings.vault_dir, "rev-parse", "HEAD").stdout.strip()
    # 3. source metadata (records) and a manifest of originals
    recs = sorted((settings.sources_dir / "records").glob("src-*.json")) if (settings.sources_dir / "records").exists() else []
    _tar(root / "source-records.tar.gz", settings.sources_dir, recs)
    add(root / "source-records.tar.gz")
    manifest_src = [{"source_id": r.stem, **{k: json.loads(r.read_text()).get(k) for k in ("content_sha256", "repo_path", "size_bytes")}} for r in recs]
    (root / "sources-manifest.json").write_text(json.dumps(manifest_src, indent=1))
    add(root / "sources-manifest.json")
    if originals == "clone":
        r = subprocess.run(["cp", "-c", "-R", str(settings.sources_dir), str(root / "sources")], capture_output=True, text=True)
        if r.returncode != 0:
            notes.append(f"originals clone failed ({r.stderr.strip()[:100]}); manifest only")
    # 4. protected (ciphertext only; the key is in the Keychain and is NOT part of any snapshot)
    prot = [p for p in settings.protected_dir.rglob("*") if p.is_file()] if settings.protected_dir.exists() else []
    _tar(root / "protected.tar.gz", settings.brain_dir, prot)
    add(root / "protected.tar.gz")
    # 5. configuration (no secrets live here)
    # config/shortcuts holds generated Shortcut files that embed a (capture-scope) token: never snapshot those
    cfg = [p for p in settings.config_dir.rglob("*") if p.is_file() and "shortcuts" not in p.relative_to(settings.config_dir).parts] if settings.config_dir.exists() else []
    _tar(root / "config.tar.gz", settings.root, cfg)
    add(root / "config.tar.gz")

    c = sqlite3.connect(root / "sqlite" / "brain.db")
    counts = {"sources": c.execute("SELECT COUNT(*) FROM sources").fetchone()[0], "schema_version": schema_version(c)}
    c.close()
    manifest = {"id": sid, "label": label, "created_at": datetime.now(UTC).isoformat(timespec="seconds"), "brain_version": __version__,
                "vault_head": vault_head, "counts": counts, "protected_files": len(prot), "originals": originals, "files": files, "notes": notes,
                "excluded_rebuildable": ["index (LanceDB/FTS/graph)", "normalized text", "logs", "temp"], "verified": None}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def list_snapshots(settings: Settings) -> list[dict]:
    d = settings.snapshots_dir
    return [json.loads(m.read_text()) for m in sorted(d.glob("*/manifest.json"))] if d.exists() else []


def verify_snapshot(settings: Settings, sid: str) -> dict:
    root = settings.snapshots_dir / sid
    man = json.loads((root / "manifest.json").read_text())
    problems = []
    for rel, meta in man["files"].items():
        p = root / rel
        if not p.exists():
            problems.append(f"missing {rel}")
        elif _sha(p) != meta["sha256"]:
            problems.append(f"hash mismatch {rel}")
    for name in ("brain.db", "conversations.db"):
        p = root / "sqlite" / name
        if p.exists():
            # read-only + immutable: no locks or journal files, so this also works on network shares (SMB cannot do SQLite locking)
            c = sqlite3.connect(f"file:{p}?mode=ro&immutable=1", uri=True)
            r = c.execute("PRAGMA integrity_check").fetchone()[0]
            c.close()
            if r != "ok":
                problems.append(f"{name} integrity_check: {r}")
    b = root / "vault.bundle"
    if b.exists():
        # `git bundle verify` must run inside a repository; use a throw-away empty one so the result
        # does not depend on the caller's working directory.
        with tempfile.TemporaryDirectory() as scratch:
            subprocess.run(["git", "init", "-q", scratch], capture_output=True, text=True)
            v = subprocess.run(["git", "bundle", "verify", str(b)], capture_output=True, text=True, cwd=scratch)
        if v.returncode != 0:
            problems.append(f"vault bundle invalid: {v.stderr.strip()[:120]}")
    for t in ("source-records.tar.gz", "protected.tar.gz", "config.tar.gz"):
        try:
            with tarfile.open(root / t) as tf:
                tf.getmembers()
        except Exception as e:  # noqa: BLE001
            problems.append(f"{t} unreadable: {type(e).__name__}")
    man["verified"] = not problems
    man["verified_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    man["problems"] = problems
    (root / "manifest.json").write_text(json.dumps(man, indent=1))
    return {"id": sid, "ok": not problems, "problems": problems}


def restore_to(settings: Settings, sid: str, target: Path) -> Path:
    """Rebuild a complete JangoAI tree from a snapshot into `target` (a NEW directory; live data is never touched)."""
    root = settings.snapshots_dir / sid
    man = json.loads((root / "manifest.json").read_text())
    target = Path(target)
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"{target} is not empty")
    (target / "brain" / "data" / "sqlite").mkdir(parents=True)
    for name in ("brain.db", "conversations.db"):
        if (root / "sqlite" / name).exists():
            shutil.copy(root / "sqlite" / name, target / "brain" / "data" / "sqlite" / name)
    if (root / "vault.bundle").exists():
        vault_dst = target / "brain" / "vault" / VAULT_NAME
        r = subprocess.run(["git", "clone", "-q", str(root / "vault.bundle"), str(vault_dst)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"vault restore failed: {r.stderr.strip()}")
    srcdir = target / "brain" / "sources"
    srcdir.mkdir(parents=True, exist_ok=True)
    for t, base in (("source-records.tar.gz", srcdir), ("protected.tar.gz", target / "brain"), ("config.tar.gz", target)):
        with tarfile.open(root / t) as tf:
            tf.extractall(base, filter="data")
    if man["originals"] == "clone" and (root / "sources").exists():
        subprocess.run(["cp", "-c", "-R", f"{root / 'sources'}/.", str(srcdir)], capture_output=True)
    (target / "logs").mkdir(exist_ok=True)
    (target / "temp").mkdir(exist_ok=True)
    return target


def restore_test(settings: Settings, sid: str | None = None) -> dict:
    """The proof that a snapshot works: restore into a scratch directory, open the databases, validate the vault, rebuild the search
    index from it and run a real query, and compare originals against the manifest. Returns a report; ok only if every check passed."""
    from ..knowledge.validate import validate_vault
    from ..knowledge.vault import Vault
    from ..search.indexer import Indexer
    from ..search.retrieve import Query, Retriever
    from ..search.store import IndexStore
    from ..db.connection import connect
    from ..sources import SourceRepository

    snaps = list_snapshots(settings)
    if not snaps:
        return {"ok": False, "checks": [], "error": "no snapshots exist"}
    sid = sid or snaps[-1]["id"]
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    ver = verify_snapshot(settings, sid)
    check("snapshot verifies (hashes, integrity, bundle)", ver["ok"], "; ".join(ver["problems"]))
    man = json.loads((settings.snapshots_dir / sid / "manifest.json").read_text())
    with tempfile.TemporaryDirectory(prefix="jango-restore-") as td:
        target = Path(td) / "JangoAI"
        try:
            restore_to(settings, sid, target)
            check("restore into scratch directory", True, str(target))
        except Exception as e:  # noqa: BLE001
            check("restore into scratch directory", False, f"{type(e).__name__}: {e}")
            return {"ok": False, "snapshot": sid, "checks": checks}
        s2 = load_settings(root=target, env={})
        conn = connect(s2.db_path)
        n = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        check("database restored with the same source count", n == man["counts"]["sources"], f"{n} vs {man['counts']['sources']}")
        if (s2.vault_dir / "_System").exists():
            vault = Vault(s2.vault_dir)
            head = _git(s2.vault_dir, "rev-parse", "HEAD").stdout.strip()
            check("vault history restored at the recorded commit", head == man["vault_head"], head[:8])
            issues = [i for i in validate_vault(vault) if i.level == "error"]
            check("restored vault validates (0 errors)", not issues, f"{len(issues)} error(s)")
            objs = len(vault.all())
            Indexer(s2, conn, IndexStore(s2), None, vault).rebuild(vectors=False)
            st = IndexStore(s2).stats()
            check("search index rebuilt from the restored vault", st["nodes"] == objs, f"{st['nodes']} nodes / {st['chunks']} chunks")
            probe = next((o.title for o in vault.all() if o.type != "source"), None)
            if probe:
                res = Retriever(IndexStore(s2), conn, None).retrieve(Query(probe, k=3))
                check("a real query returns evidence from the restored brain", bool(res.evidence), probe)
        else:
            check("vault present in snapshot", False, "no vault bundle")
        manifest = json.loads((settings.snapshots_dir / sid / "sources-manifest.json").read_text())
        missing = []
        base = target / "brain" / "sources" if man["originals"] == "clone" else settings.sources_dir
        for m in manifest:
            p = base / (m["repo_path"] or "-")
            if not m["repo_path"]:
                continue                                  # tombstoned/protected source
            if not p.exists() or _sha(p) != m["content_sha256"]:
                missing.append(m["source_id"])
        check("source originals match the manifest" + (" (restored copy)" if man["originals"] == "clone" else " (live repository)"), not missing,
              f"{len(missing)} missing/changed" if missing else f"{len(manifest)} verified")
        pf = [p for p in (target / "brain" / "protected").rglob("*") if p.is_file()]
        check("protected files restored (ciphertext)", len(pf) == man["protected_files"], f"{len(pf)}")
        conn.close()
    ok = all(c["ok"] for c in checks)
    path = settings.snapshots_dir / sid / "manifest.json"
    man = json.loads(path.read_text())
    man["restore_tested_at"] = datetime.now(UTC).isoformat(timespec="seconds") if ok else None
    man["restore_test_ok"] = ok
    path.write_text(json.dumps(man, indent=1))
    return {"ok": ok, "snapshot": sid, "checks": checks}


def prune(settings: Settings, keep_last: int = 14, min_verified: int = 3) -> list[str]:
    """Retention for OUR snapshots only. Never leaves fewer than `min_verified` verified snapshots."""
    snaps = list_snapshots(settings)
    if len(snaps) <= keep_last:
        return []
    doomed = snaps[:-keep_last]
    verified_after = [s for s in snaps if s not in doomed and s.get("verified")]
    if len(verified_after) < min_verified:
        return []
    removed = []
    for s in doomed:
        shutil.rmtree(settings.snapshots_dir / s["id"], ignore_errors=True)
        removed.append(s["id"])
    return removed
