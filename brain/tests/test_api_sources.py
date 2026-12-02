import json

import pytest
from fastapi.testclient import TestClient

from jangobrain.api.app import create_app
from jangobrain.auth import ensure_tokens, rotate_token, token_name
from jangobrain.secrets import MemorySecretStore

from .docs_fixtures import make_docx


@pytest.fixture
def store():
    s = MemorySecretStore()
    ensure_tokens(s)
    return s


@pytest.fixture
def client(settings, store):
    with TestClient(create_app(settings, store)) as c:
        yield c


def H(store, scope):
    return {"Authorization": f"Bearer {store.get(token_name(scope))}"}


# ---------- authorization boundaries ----------
@pytest.mark.parametrize("method,path", [("get", "/v1/sources"), ("get", "/v1/review"), ("get", "/v1/jobs"),
                                          ("post", "/v1/capture/text"), ("post", "/v1/capture/url"),
                                          ("get", "/v1/sources/src-x/original")])
def test_endpoints_require_a_token(client, method, path):
    r = getattr(client, method)(path)
    assert r.status_code == 401


def test_wrong_token_rejected_and_health_is_open(client):
    assert client.get("/v1/sources", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/v1/sources", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_capture_token_can_only_capture(client, store):
    cap = H(store, "capture")
    assert client.post("/v1/capture/text", json={"text": "hello"}, headers=cap).status_code == 200
    for path in ("/v1/sources", "/v1/review", "/v1/jobs"):
        assert client.get(path, headers=cap).status_code == 403


def test_admin_token_can_do_both_and_rotation_takes_effect(client, store):
    adm = H(store, "admin")
    assert client.post("/v1/capture/text", json={"text": "x"}, headers=adm).status_code == 200
    assert client.get("/v1/sources", headers=adm).status_code == 200
    old = dict(adm)
    rotate_token(store, "admin")
    import time
    client.app.state.auth._loaded = time.monotonic() - 60      # cache TTL (30s) lapses
    assert client.get("/v1/sources", headers=old).status_code == 401
    assert client.get("/v1/sources", headers=H(store, "admin")).status_code == 200


def test_no_tokens_configured_fails_closed(settings):
    with TestClient(create_app(settings, MemorySecretStore())) as c:
        assert c.get("/v1/sources", headers={"Authorization": "Bearer anything"}).status_code == 401


# ---------- capture + sources ----------
def test_file_upload_dedupe_view_original_and_retry(client, store, tmp_path):
    adm = H(store, "admin")
    f = make_docx(tmp_path / "g.docx")
    up = lambda: client.post("/v1/capture/file", headers=H(store, "capture"),  # noqa: E731
                             files={"file": ("g.docx", f.read_bytes())}, data={"user_context": "field guide"})
    first, second = up().json(), up().json()
    assert not first["duplicate"] and second["duplicate"] and first["source_id"] == second["source_id"]
    sid = first["source_id"]
    detail = client.get(f"/v1/sources/{sid}", headers=adm).json()
    assert detail["source"]["user_context"] == "field guide" and len(detail["capture_events"]) == 2
    orig = client.get(detail["view_original"], headers=adm)
    assert orig.status_code == 200 and orig.content == f.read_bytes()
    assert client.get(f"/v1/sources/{sid}/document", headers=adm).status_code == 404   # not processed yet
    assert client.post(f"/v1/sources/{sid}/retry", headers=adm).json()["job_id"]
    assert [s["source_id"] for s in client.get("/v1/sources?type=document", headers=adm).json()] == [sid]


def test_upload_limit_and_empty_upload(settings, store):
    settings.api.max_upload_mb = 1
    with TestClient(create_app(settings, store)) as c:
        h = H(store, "capture")
        assert c.post("/v1/capture/file", headers=h, files={"file": ("big.bin", b"x" * (2 * 1024 * 1024))}).status_code == 413
        assert c.post("/v1/capture/file", headers=h, files={"file": ("e.txt", b"")}).status_code == 400
    assert list(settings.temp_dir.glob("tmp*")) == []                                   # no temp leftovers


def test_url_capture_validates_and_queues(client, store):
    h = H(store, "capture")
    assert client.post("/v1/capture/url", json={"url": "file:///etc/passwd"}, headers=h).status_code == 400
    r = client.post("/v1/capture/url", json={"url": "https://example.com/a", "user_context": "why"}, headers=h)
    assert r.status_code == 200 and r.json()["queued"]


def test_unknown_source_404(client, store):
    adm = H(store, "admin")
    assert client.get("/v1/sources/src-nope", headers=adm).status_code == 404
    assert client.get("/v1/sources/src-nope/original", headers=adm).status_code == 404


def test_read_token_reads_but_cannot_mutate_or_capture(client, store):
    r = H(store, "read")
    assert client.get("/v1/sources", headers=r).status_code == 200
    assert client.get("/v1/review", headers=r).status_code == 200
    assert client.post("/v1/capture/text", json={"text": "x"}, headers=r).status_code == 403
    assert client.post("/v1/sources/src-x/retry", headers=r).status_code == 403
    assert client.post("/v1/review/1/decide", json={"action": "reject"}, headers=r).status_code == 403
    assert client.post("/v1/index/sync", headers=r).status_code == 403
    assert client.get("/v1/conversations", headers=r).status_code == 403            # private chat history stays admin-only
    assert client.post("/v1/capture/text", json={"text": "x"}, headers=H(store, "capture")).status_code == 200
    assert client.get("/v1/sources", headers=H(store, "capture")).status_code == 403


# ---------- one-endpoint mobile share ----------
def share(client, store, **kw):
    return client.post("/v1/capture/share", headers=H(store, "capture"), **kw)


def test_share_endpoint_routes_by_what_was_shared(client, store, conn):
    r = share(client, store, files={"file": ("URL.txt", b"https://example.com/article")}, data={"user_context": "read later"}).json()
    assert r["kind"] == "url" and r["queued"] and r["url"] == "https://example.com/article"
    assert share(client, store, data={"text": "https://example.com/a"}).json()["kind"] == "url"
    r = share(client, store, data={"text": "Great Pan Speed Tips\nhttps://example.com/pan"}).json()
    assert r["kind"] == "url" and r["url"] == "https://example.com/pan"
    assert share(client, store, data={"url": "see https://example.com/z please"}).json()["url"] == "https://example.com/z"
    n = share(client, store, data={"text": "Remember: rent the 600mm lens.\nAlso check the boardwalk hours at the park website https://park.example/hours and bring a long list " + "x" * 300,
                                   "user_context": "my note"}).json()
    assert n["kind"] == "text" and n["source_id"].startswith("src-")
    pdf = share(client, store, files={"file": ("scan.pdf", b"%PDF-1.4 fake pdf bytes" * 300)}).json()
    assert pdf["kind"] == "file" and not pdf["duplicate"]
    jobs = [json.loads(r["payload_json"])["url"] for r in conn.execute("SELECT payload_json FROM jobs WHERE type='web.capture'")]
    assert "https://example.com/article" in jobs and conn.execute("SELECT user_context FROM jobs j, sources s LIMIT 0").fetchall() == []


def test_share_endpoint_edge_cases_and_auth(client, store):
    assert share(client, store).status_code == 400
    assert share(client, store, data={"url": "javascript:alert(1)"}).status_code == 400
    assert share(client, store, files={"file": ("IMG_1.CR3", b"raw")}).status_code == 415
    assert client.post("/v1/capture/share", data={"text": "x"}).status_code == 401
    assert client.post("/v1/capture/share", headers=H(store, "read"), data={"text": "x"}).status_code == 403


def test_share_prefers_a_url_over_a_downloaded_page_but_never_over_a_real_file(client, store, conn):
    r = share(client, store, files={"file": ("page.html", b"<html>junk</html>", "text/html")}, data={"url": "https://example.com/article", "text": "https://example.com/article"}).json()
    assert r["kind"] == "url" and conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
    img = share(client, store, files={"file": ("photo.png", b"\x89PNG fake image bytes" * 50, "image/png")}, data={"url": "https://example.com/", "text": "photo"}).json()
    assert img["kind"] == "file"
    assert share(client, store, data={"url": "not a link", "text": "My selected text about herons"}).json()["kind"] == "text"


EMAIL = ("From: SkyJet <noreply@skyjet.example>\nSubject: Booking confirmation - Cabo\n\nYour flight is booked. Booking reference ABC123.\n"
         "Outbound: 12 March departs 6:25 PM.\n\nPrivacy policy: http://www.skyjet.example/privacy\n")


def test_an_email_containing_footer_links_is_saved_as_the_email_not_as_the_footer_page(client, store, conn):
    """Regression: the Shortcut sends the same email text as `file`, `url` and `text`; the first link inside it must not hijack the capture."""
    r = share(client, store, files={"file": ("email.txt", EMAIL.encode(), "text/plain")}, data={"url": EMAIL, "text": EMAIL, "user_context": "Cabo flight"}).json()
    assert r["kind"] == "file" and r["source_id"].startswith("src-")
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE type='web.capture'").fetchone()[0] == 0
    r2 = share(client, store, data={"url": EMAIL, "text": EMAIL.replace("Cabo", "Nashville")}).json()
    assert r2["kind"] == "text"
    short = share(client, store, data={"text": "Flight booked, ref ABC123. Details at https://skyjet.example/trip/123 thanks."}).json()
    assert short["kind"] == "text"                              # one line with a link inside is still content
    assert share(client, store, data={"text": "Great pan tips\nhttps://example.com/pan"}).json()["kind"] == "url"


def test_a_page_downloaded_by_shortcuts_with_the_same_url_still_prefers_the_url(client, store, conn):
    r = share(client, store, files={"file": ("page.html", b"<html>page</html>", "text/html")}, data={"url": "https://example.com/a", "text": "https://example.com/a"}).json()
    assert r["kind"] == "url" and conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
