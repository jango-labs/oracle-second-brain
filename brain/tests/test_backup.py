import json
import shutil
import sys

import pytest

from jangobrain.ai.fake import FakeProvider
from jangobrain.backup import snapshot as B
from jangobrain.brain.conversations import ConversationStore
from jangobrain.knowledge import temporal
from jangobrain.knowledge.models import Confidence as C, Origin
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.vault import Vault
from jangobrain.protected.store import ProtectedStore
from jangobrain.search.indexer import Indexer
from jangobrain.search.store import IndexStore
from jangobrain.secrets import MemorySecretStore
from jangobrain.sources import SourceRepository
from jangobrain.worker.runner import Worker

from .docs_fixtures import make_docx


@pytest.fixture
def brain(settings, conn):
    vault = Vault.init(settings.vault_dir)
    runs = seed(vault)
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    sid = repo.capture_file(make_docx(settings.temp_dir / "g.docx"), user_context="field guide").source_id
    settings.worker.retry_backoff_seconds = 0
    w = Worker(settings)
    while w.process_one(conn):
        pass
    conv = ConversationStore(settings)
    cid = conv.create("test chat")
    conv.add(cid, "user", "hello")
    secrets = MemorySecretStore()
    ps = ProtectedStore(settings, secrets)
    ps.create_key()
    ps.add("health", "Lab", "Cholesterol result Zanzibarquartz 180 mg/dL")
    return type("B", (), {"settings": settings, "conn": conn, "vault": vault, "runs": runs, "sid": sid, "repo": repo, "secrets": secrets})


def test_snapshot_contents_and_verification(brain):
    m = B.take_snapshot(brain.settings)
    root = brain.settings.snapshots_dir / m["id"]
    assert {"sqlite/brain.db", "sqlite/conversations.db", "vault.bundle", "source-records.tar.gz", "protected.tar.gz", "config.tar.gz",
            "sources-manifest.json"} <= set(m["files"])
    assert m["counts"]["sources"] == 1 and m["vault_head"] and m["protected_files"] == 1
    assert B.verify_snapshot(brain.settings, m["id"]) == {"id": m["id"], "ok": True, "problems": []}
    assert not (root / "index").exists() and not list(root.rglob("*.lance"))             # rebuildable data is excluded


def test_snapshot_never_contains_the_protected_key_or_plaintext(brain):
    m = B.take_snapshot(brain.settings)
    blob = b"".join(p.read_bytes() for p in (brain.settings.snapshots_dir / m["id"]).rglob("*") if p.is_file())
    assert b"Zanzibarquartz" not in blob and brain.secrets.get("protected_key").encode() not in blob


def test_snapshot_captures_uncommitted_obsidian_edits(brain):
    note = brain.settings.vault_dir / "41_Preferences" / "Coffee roast.md"
    note.write_text(note.read_text() + "\nMy own thought added in Obsidian, not yet committed.\n")
    m = B.take_snapshot(brain.settings)
    assert not B._git(brain.settings.vault_dir, "status", "--porcelain").stdout.strip()
    assert B.restore_test(brain.settings, m["id"])["ok"]


def test_restore_test_passes_and_proves_a_working_brain(brain):
    m = B.take_snapshot(brain.settings)
    r = B.restore_test(brain.settings, m["id"])
    assert r["ok"], r
    names = " | ".join(c["check"] for c in r["checks"])
    for expected in ("snapshot verifies", "restore into scratch", "same source count", "vault history restored", "validates", "index rebuilt", "real query",
                     "originals match", "protected files restored"):
        assert expected in names
    man = json.loads((brain.settings.snapshots_dir / m["id"] / "manifest.json").read_text())
    assert man["restore_test_ok"] and man["verified"]


def test_restore_reproduces_data_exactly(brain, tmp_path):
    m = B.take_snapshot(brain.settings)
    target = B.restore_to(brain.settings, m["id"], tmp_path / "restored")
    from jangobrain.config import load_settings
    s2 = load_settings(root=target, env={})
    v2 = Vault(s2.vault_dir)
    assert {o.id for o in v2.all()} == {o.id for o in brain.vault.all()}
    assert [f.statement for f in v2.get("pref-coffee-roast").facts] == [f.statement for f in brain.vault.get("pref-coffee-roast").facts]
    assert (target / "brain" / "sources" / "records" / f"{brain.sid}.json").exists()
    import sqlite3
    assert sqlite3.connect(s2.sqlite_dir / "conversations.db").execute("SELECT content FROM messages").fetchone()[0] == "hello"
    with pytest.raises(FileExistsError):
        B.restore_to(brain.settings, m["id"], target)                                  # never merges into existing data


def test_corrupted_snapshot_fails_verification_and_restore_test(brain):
    m = B.take_snapshot(brain.settings)
    f = brain.settings.snapshots_dir / m["id"] / "vault.bundle"
    f.write_bytes(f.read_bytes()[:-20])
    assert not B.verify_snapshot(brain.settings, m["id"])["ok"]
    r = B.restore_test(brain.settings, m["id"])
    assert not r["ok"] and any(not c["ok"] for c in r["checks"])


def test_lost_original_is_caught_not_papered_over(brain):
    m = B.take_snapshot(brain.settings)
    p = brain.repo.original_path(brain.sid)
    p.chmod(0o644)
    p.unlink()
    r = B.restore_test(brain.settings, m["id"])
    assert not r["ok"] and any("originals match" in c["check"] and not c["ok"] for c in r["checks"])


@pytest.mark.skipif(sys.platform != "darwin", reason="clone mode uses APFS copy-on-write clones (macOS only)")
def test_clone_mode_keeps_originals_inside_the_snapshot_and_survives_loss(brain):
    m = B.take_snapshot(brain.settings, originals="clone")
    p = brain.repo.original_path(brain.sid)
    p.chmod(0o644)
    p.unlink()
    r = B.restore_test(brain.settings, m["id"])
    assert r["ok"], r


def test_prune_keeps_minimum_verified_snapshots(brain, monkeypatch):
    import time
    ids = []
    for _ in range(5):
        ids.append(B.take_snapshot(brain.settings)["id"])
        time.sleep(1.1)
    assert B.prune(brain.settings, keep_last=2) == []                                  # nothing verified yet: refuses to delete
    for i in ids:
        B.verify_snapshot(brain.settings, i)
    assert B.prune(brain.settings, keep_last=3, min_verified=3) == ids[:2]
    assert [m["id"] for m in B.list_snapshots(brain.settings)] == ids[2:]


def test_snapshot_job_runs_in_worker(brain):
    from jangobrain.db import queue
    queue.enqueue(brain.conn, "backup.snapshot", {})
    Worker(brain.settings).process_one(brain.conn)
    assert len(B.list_snapshots(brain.settings)) == 1 and B.list_snapshots(brain.settings)[0]["verified"]


# ---------- processing-run revert ----------
def test_revert_run_restores_previous_knowledge(brain):
    out = brain.vault.revert_run(brain.runs["update"])
    assert out["reverted"] and out["files"] == ["41_Preferences/Coffee roast.md"]
    pref = brain.vault.get("pref-coffee-roast")
    assert [(f.statement, f.state.value) for f in pref.facts] == [("Prefers dark roast coffee.", "CURRENT")]
    from jangobrain.knowledge.validate import validate_vault
    assert validate_vault(brain.vault) == []


def test_revert_refuses_when_later_run_touched_the_same_note_or_tree_is_dirty(brain):
    with brain.vault.transaction("t", "later change") as tx:
        o = tx.get("pref-coffee-roast")
        temporal.add_fact(o, "Likes espresso.", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
        tx.touch(o)
    out = brain.vault.revert_run(brain.runs["update"])
    assert not out["reverted"] and "later change" in out["reasons"][0]
    note = brain.settings.vault_dir / "04_Photography" / "Panning.md"
    note.write_text(note.read_text() + "\nedit\n")
    out2 = brain.vault.revert_run(brain.runs["seed"])
    assert not out2["reverted"] and any("uncommitted" in r for r in out2["reasons"])


def test_snapshots_never_include_generated_shortcut_files_that_embed_tokens(brain):
    d = brain.settings.config_dir / "shortcuts"
    d.mkdir(parents=True)
    (d / "Save to Jango Brain.shortcut").write_bytes(b"Authorization: Bearer SUPER-SECRET-CAPTURE-TOKEN")
    (brain.settings.config_dir / "brain.yaml").write_text("api:\n  port: 8710\n")
    m = B.take_snapshot(brain.settings)
    import tarfile
    names = tarfile.open(brain.settings.snapshots_dir / m["id"] / "config.tar.gz").getnames()
    assert "config/brain.yaml" in names and not [n for n in names if "shortcut" in n]
    blob = b"".join(p.read_bytes() for p in (brain.settings.snapshots_dir / m["id"]).rglob("*") if p.is_file())
    assert b"SUPER-SECRET-CAPTURE-TOKEN" not in blob


def test_two_snapshots_in_the_same_second_do_not_collide(brain):
    a, b = B.take_snapshot(brain.settings), B.take_snapshot(brain.settings)
    assert a["id"] != b["id"] and B.verify_snapshot(brain.settings, b["id"])["ok"]
    assert [m["id"] for m in B.list_snapshots(brain.settings)][-2:] == sorted([a["id"], b["id"]])
