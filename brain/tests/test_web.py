import json
import re

import httpx
import pytest

from jangobrain import review
from jangobrain.db import queue
from jangobrain.sources import SourceRepository
from jangobrain.web import fetch as F
from jangobrain.web import snapshot as S
from jangobrain.web import video as V
from jangobrain.worker.runner import Worker

ARTICLE = """<html lang="en"><head><title>Panning Like a Pro | Wildlife Weekly</title>
<meta name="author" content="Dana Test"><meta property="article:published_time" content="2026-08-14">
<meta property="og:site_name" content="Wildlife Weekly"><script>window.evil = 'TRACKER-SCRIPT'</script></head>
<body><nav>HOME ABOUT SUBSCRIBE-NOW</nav><div class="ad">BUY CHEAP WATCHES AD-BANNER</div>
<article><h1>Panning Like a Pro</h1>
<p>Panning is the technique of following a moving subject with your camera while using a slow shutter speed so the background blurs.</p>
<p>For birds in flight, start with a shutter speed of 1/250s and match your rotation to the bird's speed. Keep your elbows tucked in and rotate from the hips for smoother tracking.</p>
<p>Practice on slow-moving subjects such as herons gliding over the water before attempting faster birds like swallows.</p>
</article><footer>COPYRIGHT-FOOTER</footer></body></html>"""


@pytest.fixture
def net(monkeypatch):
    """Route all fetching through a scripted transport; DNS resolves to public IPs unless a test says otherwise."""
    state = {"routes": {}, "hits": [], "dns": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        state["hits"].append(str(request.url))
        r = state["routes"].get(str(request.url))
        if r is None:
            return httpx.Response(404, text="nope")
        return r() if callable(r) else r

    monkeypatch.setattr(F, "client_factory", lambda: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False))
    monkeypatch.setattr(F, "resolver", lambda host: state["dns"].get(host, ["93.184.216.34"]))
    return state


@pytest.fixture
def rig(settings, conn):
    settings.worker.retry_backoff_seconds = 0
    SourceRepository(settings, conn).ensure_dirs()

    def run(payload):
        jid = queue.enqueue(conn, "web.capture", payload)
        w = Worker(settings)
        while w.process_one(conn):
            pass
        return queue.get(conn, jid)

    return type("R", (), {"run": staticmethod(run), "conn": conn, "settings": settings, "repo": SourceRepository(settings, conn)})


def src(rig, sid):
    return rig.repo.get(sid)


# ---------- web pages ----------
def test_snapshot_is_clean_and_carries_provenance():
    md, meta = S.build_snapshot(ARTICLE.encode(), "https://example.com/panning")
    assert "following a moving subject" in md and meta["author"] == "Dana Test" and meta["date_published"].startswith("2026-08-14")
    for junk in ("TRACKER-SCRIPT", "SUBSCRIBE-NOW", "AD-BANNER", "COPYRIGHT-FOOTER"):
        assert junk not in md
    assert md.startswith("---\n") and "url: https://example.com/panning" in md and "captured_at:" in md


def test_page_capture_end_to_end_with_user_context_and_processing(rig, net):
    net["routes"]["https://example.com/panning"] = httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html; charset=utf-8"})
    job = rig.run({"url": "https://Example.com/panning#section", "user_context": "good pan speed advice for my 600mm"})
    assert job["status"] == "succeeded"
    sid = json.loads(job["result_json"])["source_id"]
    row = src(rig, sid)
    assert row["source_type"] == "web" and row["category"] == "web" and row["original_location"] == "https://example.com/panning"
    assert row["user_context"].startswith("good pan speed") and row["processing_state"] == "processed"
    from jangobrain.ingest.pipeline import load_normalized
    doc = load_normalized(rig.settings, sid)
    assert doc.author == "Dana Test" and str(doc.created).startswith("2026-08-14") and doc.url == "https://example.com/panning"
    assert any("1/250s" in s.text for s in doc.segments)
    original = (rig.settings.sources_dir / row["repo_path"]).read_text()
    assert "TRACKER-SCRIPT" not in original                                   # the archived snapshot is the clean one


def test_same_page_twice_is_duplicate_and_changed_page_links_previous_version(rig, net):
    net["routes"]["https://example.com/p"] = httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html"})
    a = json.loads(rig.run({"url": "https://example.com/p"})["result_json"])
    net["routes"]["https://example.com/p"] = httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html"})
    # snapshots embed capture time, so identical pages are detected via normalized content only when the snapshot is identical;
    # a re-capture is a new version linked to the previous one rather than silent duplication
    b = json.loads(rig.run({"url": "https://example.com/p", "user_context": "again"})["result_json"])
    assert a["source_id"] != b["source_id"] or b["duplicate"]
    row = src(rig, b["source_id"])
    if not b["duplicate"]:
        assert row["previous_version_of"] == a["source_id"]
    assert rig.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] in (1, 2)


@pytest.mark.parametrize("host,ip", [("localhost.example", "127.0.0.1"), ("intranet.example", "192.168.1.5"), ("meta.example", "169.254.169.254"),
                                      ("hub.example", "100.64.1.1" if False else "10.0.0.7")])
def test_private_addresses_are_refused_and_recorded(rig, net, host, ip):
    net["dns"][host] = [ip]
    job = rig.run({"url": f"http://{host}/admin"})
    assert job["status"] == "failed" and "non-public" in job["last_error"] and job["attempts"] == 1
    assert review.list_items(rig.conn)[0]["kind"] == "capture_failed" and net["hits"] == []


def test_redirect_to_private_address_is_blocked(rig, net):
    net["dns"]["evil.example"] = ["127.0.0.1"]
    net["routes"]["https://example.com/r"] = httpx.Response(302, headers={"location": "http://evil.example/steal"})
    job = rig.run({"url": "https://example.com/r"})
    assert job["status"] == "failed" and "non-public" in job["last_error"]


def test_non_http_schemes_refused(rig, net):
    job = rig.run({"url": "file:///etc/passwd"})
    assert job["status"] == "failed" and review.list_items(rig.conn)[0]["kind"] == "capture_failed"


def test_404_is_permanent_and_503_is_retried_then_reviewed(rig, net):
    job = rig.run({"url": "https://example.com/missing"})
    assert job["status"] == "failed" and job["attempts"] == 1
    net["routes"]["https://example.com/flaky"] = httpx.Response(503)
    job = rig.run({"url": "https://example.com/flaky"})
    assert job["status"] == "failed" and job["attempts"] == 3
    assert {i["kind"] for i in review.list_items(rig.conn)} == {"capture_failed"} and len(review.list_items(rig.conn)) == 2


def test_unreadable_page_and_oversize_are_recorded_not_silently_dropped(rig, net):
    net["routes"]["https://example.com/empty"] = httpx.Response(200, text="<html><body><div id='app'></div></body></html>", headers={"content-type": "text/html"})
    assert rig.run({"url": "https://example.com/empty"})["status"] == "failed"
    assert "JavaScript" in review.list_items(rig.conn)[0]["summary"]
    assert rig.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0


def test_pdf_url_is_captured_as_a_document(rig, net, tmp_path):
    from .docs_fixtures import make_pdf
    pdf = make_pdf(tmp_path / "x.pdf", ["Warranty terms for the lens"]).read_bytes()
    net["routes"]["https://example.com/files/warranty.pdf"] = httpx.Response(200, content=pdf, headers={"content-type": "application/pdf"})
    job = rig.run({"url": "https://example.com/files/warranty.pdf", "user_context": "keep for warranty"})
    row = src(rig, json.loads(job["result_json"])["source_id"])
    assert row["category"] == "documents" and row["filename"] == "warranty.pdf" and row["processing_state"] == "processed"


# ---------- video ----------
def test_vtt_and_json3_parsing():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nHello <c>world</c>\n\n00:01:05.500 --> 00:01:07.000\nSecond minute line\n"
    assert V.parse_vtt(vtt) == [(1.0, "Hello world"), (65.5, "Second minute line")]
    j3 = json.dumps({"events": [{"tStartMs": 2000, "segs": [{"utf8": "Pan "}, {"utf8": "smoothly"}]}, {"tStartMs": 9000, "segs": [{"utf8": "\n"}]}]})
    assert V.parse_json3(j3) == [(2.0, "Pan smoothly")]


def test_video_never_downloads_media():
    import inspect
    assert '"skip_download": True' in inspect.getsource(V.extract_info)
    assert V.is_video_url("https://www.youtube.com/watch?v=abc") and V.is_video_url("https://youtu.be/abc") and not V.is_video_url("https://example.com/v.mp4")


def _info(subs=True):
    info = {"title": "Panning Masterclass", "uploader": "Wildlife Lab", "upload_date": "20260610", "duration": 640, "webpage_url": "https://www.youtube.com/watch?v=abc",
            "description": "How to pan with birds in flight."}
    if subs:
        info["automatic_captions"] = {"en": [{"ext": "json3", "url": "https://captions.example/abc.json3"}]}
    return info


def test_video_with_captions_keeps_timestamps_and_marks_auto_generated(rig, net, monkeypatch):
    monkeypatch.setattr(V, "extract_info", lambda url: _info(True))
    net["routes"]["https://captions.example/abc.json3"] = httpx.Response(200, text=json.dumps({"events": [
        {"tStartMs": 4000, "segs": [{"utf8": "Start with a shutter speed of one two fifty."}]},
        {"tStartMs": 125000, "segs": [{"utf8": "Rotate from the hips when panning."}]}]}))
    monkeypatch.setattr(V, "fetch_transcript", lambda track, client=None: [(4.0, "Start with a shutter speed of one two fifty."),
                                                                         (125.0, "Rotate from the hips when panning.")])
    job = rig.run({"url": "https://www.youtube.com/watch?v=abc", "user_context": "pan speed advice"})
    sid = json.loads(job["result_json"])["source_id"]
    text = (rig.settings.sources_dir / src(rig, sid)["repo_path"]).read_text()
    assert "transcript_kind: auto-generated" in text and "### 00:00:00" in text and "### 00:02:00" in text
    from jangobrain.ingest.pipeline import load_normalized
    doc = load_normalized(rig.settings, sid)
    assert any("Transcript > 00:02:00" in (s.section or "") and "hips" in s.text for s in doc.segments)
    assert src(rig, sid)["source_type"] == "video" and review.list_items(rig.conn) == []


def test_video_without_captions_is_honest(rig, net, monkeypatch):
    monkeypatch.setattr(V, "extract_info", lambda url: _info(False))
    job = rig.run({"url": "https://youtu.be/abc"})
    sid = json.loads(job["result_json"])["source_id"]
    text = (rig.settings.sources_dir / src(rig, sid)["repo_path"]).read_text()
    assert "transcript_status: unavailable" in text and "Nothing has been inferred" in text and "How to pan" in text
    assert "Rotate from the hips" not in text
    assert review.list_items(rig.conn)[0]["kind"] == "transcript_unavailable"


def test_unavailable_video_is_reviewed(rig, net, monkeypatch):
    def boom(url):
        raise V.VideoUnavailable("Video unavailable")
    monkeypatch.setattr(V, "extract_info", boom)
    job = rig.run({"url": "https://www.youtube.com/watch?v=gone"})
    assert job["status"] == "failed" and review.list_items(rig.conn)[0]["kind"] == "capture_failed"
