import json
import os
import shutil

import pytest

from jangobrain.backup import mirror as M
from jangobrain.backup import snapshot as B
from jangobrain.brain import health
from jangobrain.config import BackupSettings
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.vault import Vault
from jangobrain.protected.store import ProtectedStore
from jangobrain.secrets import MemorySecretStore
from jangobrain.sources import SourceRepository
from jangobrain.worker.runner import Worker

from .docs_fixtures import make_docx


@pytest.fixture
def world(settings, conn, tmp_path):
    vault = Vault.init(settings.vault_dir)
    seed(vault)
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    sid = repo.capture_file(make_docx(settings.temp_dir / "g.docx"), user_context="guide").source_id
    settings.worker.retry_backoff_seconds = 0
    w = Worker(settings)
    while w.process_one(conn):
        pass
    ps = ProtectedStore(settings, MemorySecretStore())
    ps.create_key()
    ps.add("health", "Lab", "Cholesterol Zanzibarquartz result")
    (settings.config_dir / "shortcuts").mkdir(parents=True, exist_ok=True)
    (settings.config_dir / "shortcuts" / "x.shortcut").write_bytes(b"Bearer SECRET-TOKEN")
    (settings.config_dir / "brain.yaml").write_text("api:\n  port: 8710\n")
    nas = tmp_path / "nas"
    nas.mkdir()
    settings.backup = BackupSettings(mirror_dir=str(nas), require_mount=False)
    return type("W", (), {"s": settings, "conn": conn, "nas": nas, "sid": sid, "repo": repo})


def test_mirror_copies_everything_irreplaceable_and_verifies(world):
    st = M.mirror(world.s)
    root = world.nas / "JangoAI-backup"
    assert st["ok"] and st["verified"]["originals"] == 1 and (root / "MIRROR.json").exists()
    assert any((root / "vault").rglob("Coffee roast.md")) and any((root / "sources").rglob("*.docx")) and any((root / "snapshots").glob("*/manifest.json"))
    assert any((root / "protected").rglob("*.rec"))
    blob = b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file() and p.suffix in (".rec", ".orig", ".json", ".yaml"))
    assert b"Zanzibarquartz" not in blob and b"SECRET-TOKEN" not in b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())
    assert not (root / "config" / "shortcuts").exists()


def test_mirror_never_deletes_from_the_nas(world):
    M.mirror(world.s)
    keep = world.nas / "JangoAI-backup" / "sources" / "keep-me.txt"
    keep.write_text("older copy that was removed locally")
    M.mirror(world.s)
    assert keep.exists()


def test_restore_works_from_the_nas_copy_alone(world):
    M.mirror(world.s)
    ms = M.mirror_settings(world.s)
    assert B.restore_test(ms)["ok"]
    # even if the Mac's own originals and snapshots vanish, the NAS copy restores
    shutil.rmtree(world.s.snapshots_dir)
    for p in world.s.sources_dir.rglob("*"):
        if p.is_file():
            p.chmod(0o644)
    assert B.restore_test(M.mirror_settings(world.s))["ok"]


def test_corrupted_nas_copy_is_detected(world):
    M.mirror(world.s)
    orig = next((world.nas / "JangoAI-backup" / "sources").rglob("*.docx"))
    orig.chmod(0o644)
    orig.write_bytes(b"bit rot on the NAS")
    v = M.verify_mirror(world.s)
    assert not v["ok"] and any("hash mismatch" in p for p in v["problems"])
    assert M.mirror(world.s)["ok"]                      # the next run notices the difference and repairs the NAS copy from the good original
    assert M.verify_mirror(world.s)["ok"]


def test_refuses_when_the_nas_is_missing_or_is_the_macs_own_disk(world, tmp_path):
    world.s.backup = BackupSettings(mirror_dir=str(tmp_path / "not-mounted"), require_mount=True)
    with pytest.raises(M.MirrorUnavailable, match="not available"):
        M.mirror(world.s)
    local = tmp_path / "local-folder"
    local.mkdir()
    world.s.backup = BackupSettings(mirror_dir=str(local), require_mount=True)
    with pytest.raises(M.MirrorUnavailable, match="Mac's own disk"):
        M.mirror(world.s)
    world.s.backup = BackupSettings()
    with pytest.raises(M.MirrorUnavailable, match="no NAS folder configured"):
        M.mirror(world.s)


def test_refuses_when_the_nas_is_too_full(world, monkeypatch):
    real = shutil.disk_usage
    monkeypatch.setattr(M.shutil, "disk_usage", lambda p: type("U", (), {"free": 1000, "total": 10**9, "used": 0})())
    with pytest.raises(M.MirrorUnavailable, match="not enough space"):
        M.mirror(world.s)
    monkeypatch.setattr(M.shutil, "disk_usage", real)


def test_health_reports_nas_state(world):
    codes = lambda: {i["code"] for i in health.compute(world.s, world.conn, None, Vault(world.s.vault_dir), check_services=False)["issues"]}  # noqa: E731
    assert "mirror_never" in codes()
    M.mirror(world.s)
    c = codes()
    assert not {"mirror_never", "mirror_failed", "mirror_old", "nas_unmounted"} & c
    shutil.rmtree(world.nas)
    assert "nas_unmounted" in codes()
    st = json.loads(M.state_path(world.s).read_text())
    st["at"] = "2026-01-01T00:00:00+00:00"
    M.state_path(world.s).write_text(json.dumps(st))
    world.nas.mkdir()
    assert "mirror_old" in codes()


def test_backup_folder_respects_the_size_cap_for_a_shared_nas(world):
    M.mirror(world.s)
    world.s.backup = BackupSettings(mirror_dir=str(world.nas), require_mount=False, max_gb=0.000001)     # ~1 KB
    with pytest.raises(M.MirrorUnavailable, match="exceed your"):
        M.mirror(world.s)
    stray = world.nas / "PC-files"
    stray.mkdir()
    (stray / "taxes.pdf").write_text("belongs to the PC")
    world.s.backup = BackupSettings(mirror_dir=str(world.nas), require_mount=False)
    M.mirror(world.s)
    assert (stray / "taxes.pdf").read_text() == "belongs to the PC"        # never touches anything outside JangoAI-backup
