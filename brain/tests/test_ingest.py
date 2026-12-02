import json
import os
import shutil
import stat
import time

import pytest

from jangobrain import review
from jangobrain.db import queue
from jangobrain.ingest import inbox, pipeline
from jangobrain.ingest.extractors import extract
from jangobrain.ingest.models import UnsupportedFormat
from jangobrain.sources import SourceRepository, sha256_file
from jangobrain.worker.runner import Worker

from .docs_fixtures import make_docx, make_pdf, make_pptx, make_scanned_pdf, make_text_image, make_xlsx

needs_ocr = pytest.mark.skipif(not os.path.exists(os.path.expanduser("~/JangoAI/bin/jango-ocr")), reason="OCR helper not built")


@pytest.fixture
def repo(settings, conn):
    r = SourceRepository(settings, conn)
    r.ensure_dirs()
    return r


@pytest.fixture
def src(tmp_path):
    d = tmp_path / "src"
    d.mkdir()
    return d


def run_worker(settings, conn, max_jobs=20):
    w = Worker(settings)
    settings.worker.retry_backoff_seconds = 0
    n = 0
    while n < max_jobs and w.process_one(conn):
        n += 1
    return n


# ---------- repository ----------
def test_capture_preserves_immutable_original_with_hash(repo, src):
    f = src / "a.txt"
    f.write_text("hello brain")
    res = repo.capture_file(f, user_context="why I saved it")
    row = repo.get(res.source_id)
    dest = repo.root / row["repo_path"]
    assert res.source_id == f"src-{sha256_file(f)[:12]}" and not res.duplicate and res.job_id
    assert dest.read_text() == "hello brain" and f.exists()          # original untouched, copy kept
    assert not os.access(dest, os.W_OK) and stat.S_IMODE(dest.stat().st_mode) == 0o444
    rec = json.loads((repo.records / f"{res.source_id}.json").read_text())
    assert rec["content_sha256"] == sha256_file(f) and rec["user_context"] == "why I saved it"
    assert row["category"] == "documents" and repo.verify() == []


def test_duplicate_capture_creates_no_new_source_or_job(repo, conn, src):
    f = src / "a.txt"
    f.write_text("same bytes")
    first = repo.capture_file(f)
    g = src / "renamed.txt"
    shutil.copy(f, g)
    second = repo.capture_file(g, user_context="saved again from email", channel="mail")
    assert second.duplicate and second.source_id == first.source_id and second.job_id is None
    assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE type='ingest.source'").fetchone()[0] == 1
    ev = conn.execute("SELECT duplicate FROM capture_events ORDER BY id").fetchall()
    assert [e[0] for e in ev] == [0, 1]
    assert repo.get(first.source_id)["user_context"] == "saved again from email"   # new context is not lost


def test_text_capture_becomes_markdown_original(repo):
    res = repo.capture_text("Remember the heron spot.", title="Heron note", user_context="voice memo transcript")
    assert repo.original_path(res.source_id).name == "Heron note.md"
    assert "Remember the heron spot." in repo.original_path(res.source_id).read_text()


def test_verify_detects_tampering_and_missing(repo, src):
    f = src / "a.txt"
    f.write_text("x")
    sid = repo.capture_file(f).source_id
    p = repo.original_path(sid)
    p.chmod(0o644)
    p.write_text("tampered")
    assert repo.verify() == [{"source_id": sid, "problem": "hash_mismatch"}]
    p.unlink()
    assert repo.verify() == [{"source_id": sid, "problem": "missing_original"}]


def test_index_rebuilds_from_records(repo, conn, src):
    f = src / "a.txt"
    f.write_text("rebuild me")
    sid = repo.capture_file(f, user_context="ctx").source_id
    conn.execute("DELETE FROM capture_events")
    conn.execute("DELETE FROM source_stages")
    conn.execute("DELETE FROM sources")
    assert repo.rebuild_index() == 1
    assert repo.get(sid)["user_context"] == "ctx"


# ---------- extractors keep locators ----------
def test_pdf_pages(settings, src):
    d = extract(make_pdf(src / "a.pdf", ["Page one text about herons", "Page two text about egrets"]), settings)
    assert [s.locator for s in d.segments] == ["p. 1", "p. 2"] and not d.ocr_used and d.meta["page_count"] == 2


def test_machine_readable_pdf_does_not_trigger_ocr(settings, src, monkeypatch):
    import jangobrain.ingest.extractors.pdf_x as px

    monkeypatch.setattr(px, "run_ocr", lambda *a, **k: (_ for _ in ()).throw(AssertionError("OCR must not run")))
    extract(make_pdf(src / "a.pdf", ["Plenty of machine readable text on this page"]), settings)


@needs_ocr
def test_scanned_pdf_falls_back_to_ocr(settings, src):
    d = extract(make_scanned_pdf(src / "scan.pdf", "Warranty 5521"), settings)
    assert d.ocr_used and "5521" in d.full_text() and d.segments[0].locator == "p. 1"


@needs_ocr
def test_image_ocr_and_metadata(settings, src):
    d = extract(make_text_image(src / "shot.png", "Receipt 9917"), settings)
    assert "9917" in d.full_text() and d.meta["width"] == 1000


def test_docx_sections_and_tables(settings, src):
    d = extract(make_docx(src / "a.docx"), settings)
    assert d.title == "Synthetic Field Guide" and d.author == "Test Author"
    assert any(s.section == "Birds in Flight > Exposure" for s in d.segments)
    assert any(s.kind == "table" and "Heron | 1/1600" in s.text for s in d.segments)


def test_pptx_slides_and_notes(settings, src):
    d = extract(make_pptx(src / "a.pptx"), settings)
    loc = [s.locator for s in d.segments]
    assert "slide 1" in loc and "slide 1 notes" in loc and "slide 2" in loc


def test_xlsx_sheets_and_ranges(settings, src):
    d = extract(make_xlsx(src / "a.xlsx"), settings)
    assert {s.sheet for s in d.segments} == {"Lenses", "Notes"}
    assert d.segments[0].locator == "Lenses!A1:C3" and "Focal: 600" in d.segments[0].text


def test_markdown_heading_paths_and_html_cleaning(settings, src):
    (src / "n.md").write_text("---\ntitle: My Note\n---\n# Top\nintro\n## Sub\ndetail here\n")
    d = extract(src / "n.md", settings)
    assert d.title == "My Note" and [s.section for s in d.segments] == ["Top", "Top > Sub"]
    (src / "p.html").write_text("<html><head><title>T</title><meta name='author' content='Ann'></head><body><nav>MENU</nav>"
                                "<script>evil()</script><article><h1>Head</h1><p>Real content.</p></article><footer>FOOT</footer></body></html>")
    h = extract(src / "p.html", settings)
    assert h.author == "Ann" and "Real content." in h.full_text() and "MENU" not in h.full_text() and "evil" not in h.full_text()


def test_unsupported_extension_raises():
    with pytest.raises(UnsupportedFormat):
        from jangobrain.config import load_settings
        extract(__import__("pathlib").Path("x.xyz"), load_settings(root=__import__("pathlib").Path("/tmp/none"), env={}))


# ---------- pipeline through the worker ----------
def test_end_to_end_processing(settings, conn, repo, src):
    sid = repo.capture_file(make_docx(src / "guide.docx")).source_id
    run_worker(settings, conn)
    assert repo.get(sid)["processing_state"] == "processed" and repo.get(sid)["ingested_at"]
    stages = {s["stage"]: s["status"] for s in pipeline.stages_for(conn, sid)}
    assert {k: stages[k] for k in ("identify", "extract", "normalize")} == {"identify": "succeeded", "extract": "succeeded", "normalize": "succeeded"}
    assert set(stages.values()) == {"succeeded"}
    doc = pipeline.load_normalized(settings, sid)
    assert doc.source_id == sid and doc.segments[0].id == "s0001" and doc.title == "Synthetic Field Guide"
    assert json.loads((repo.records / f"{sid}.json").read_text())["processing_state"] == "processed"


def test_corrupt_file_fails_visibly_into_review_and_can_be_retried(settings, conn, repo, src):
    bad = src / "broken.pdf"
    bad.write_bytes(b"%PDF-1.4 this is not really a pdf")
    sid = repo.capture_file(bad).source_id
    run_worker(settings, conn)
    row = repo.get(sid)
    assert row["processing_state"] == "failed" and "extract" in row["last_error"]
    items = review.list_items(conn)
    assert [i["kind"] for i in items] == ["ingest_failed"] and items[0]["source_id"] == sid
    assert queue.counts(conn)["failed"] == 1                         # the job itself stays visible too
    # retry: replace nothing, still fails, but no duplicate review item
    pipeline.requeue(conn, sid)
    run_worker(settings, conn)
    assert len(review.list_items(conn)) == 1


def test_unsupported_format_is_recorded_not_dropped(settings, conn, repo, src):
    f = src / "mystery.xyz"
    f.write_text("data")
    sid = repo.capture_file(f).source_id
    run_worker(settings, conn)
    assert repo.get(sid)["processing_state"] == "unsupported"
    assert review.list_items(conn)[0]["kind"] == "unsupported_format"
    assert repo.original_path(sid).exists()                           # still preserved


def test_transient_failure_retries_then_reaches_review(settings, conn, repo, src, monkeypatch):
    sid = repo.capture_file(make_docx(src / "a.docx")).source_id
    calls = {"n": 0}

    def flaky(pc):
        calls["n"] += 1
        raise OSError("disk hiccup")

    pipeline.register_stage("extract", 20, flaky)
    try:
        run_worker(settings, conn)
    finally:
        pipeline.register_stage("extract", 20, pipeline.stage_extract)
    assert calls["n"] == 3                                            # max_attempts
    assert repo.get(sid)["processing_state"] == "failed"
    assert review.list_items(conn)[0]["kind"] == "ingest_failed" and "3 attempt" in review.list_items(conn)[0]["summary"]


def test_failed_source_succeeds_after_manual_retry_and_clears_review(settings, conn, repo, src):
    sid = repo.capture_file(make_docx(src / "a.docx")).source_id
    pipeline.register_stage("extract", 20, lambda pc: (_ for _ in ()).throw(OSError("temporarily broken")))
    try:
        run_worker(settings, conn)
    finally:
        pipeline.register_stage("extract", 20, pipeline.stage_extract)
    assert review.list_items(conn)
    pipeline.requeue(conn, sid)
    run_worker(settings, conn)
    assert repo.get(sid)["processing_state"] == "processed" and review.list_items(conn) == []


def test_reprocessing_processed_source_is_a_noop(settings, conn, repo, src):
    sid = repo.capture_file(make_docx(src / "a.docx")).source_id
    run_worker(settings, conn)
    ctx = __import__("jangobrain.worker.handlers", fromlist=["JobContext"]).JobContext(settings, conn)
    assert pipeline.process_source(ctx, sid) == {"status": "already_processed"}


# ---------- inbox ----------
def test_drop_folder_captures_and_clears(settings, conn, repo, src):
    f = repo.root / "inbox" / "dropped.docx"
    make_docx(f)
    os.utime(f, (time.time() - 10, time.time() - 10))
    fresh = repo.root / "inbox" / "still-writing.txt"
    fresh.write_text("partial")
    out = inbox.scan_drop_folder(settings, repo)
    assert out["captured"] == 1 and out["skipped_in_progress"] == 1
    assert not f.exists() and fresh.exists()


def test_vault_inbox_notes_are_copied_never_moved_or_edited(settings, conn, repo):
    from jangobrain.knowledge.vault import Vault

    Vault.init(settings.vault_dir)
    note = settings.vault_dir / "00_Inbox" / "quick idea.md"
    note.write_text("# Quick idea\nTry a 1/3200 shutter.\n")
    before = note.read_bytes()
    assert inbox.scan_vault_inbox(settings, repo)["captured"] == 1
    assert inbox.scan_vault_inbox(settings, repo)["captured"] == 0       # not recaptured
    assert note.read_bytes() == before


def test_audio_voice_note_is_stored_not_failed(settings, conn, repo, src):
    f = src / "voice-note.webm"
    f.write_bytes(b"\x1aE\xdf\xa3 fake webm audio")
    sid = repo.capture_file(f, user_context="voice context", user_context_kind="voice").source_id
    run_worker(settings, conn)
    assert repo.get(sid)["processing_state"] == "stored" and repo.get(sid)["user_context_kind"] == "voice"
    assert review.list_items(conn) == [] and repo.original_path(sid).exists()
    assert queue.counts(conn)["failed"] == 0
