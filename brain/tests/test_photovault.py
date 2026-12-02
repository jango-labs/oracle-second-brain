import httpx
import pytest

from jangobrain.connectors.hub import Connectors
from jangobrain.connectors.photovault import PhotoVaultClient, is_raw
from jangobrain.secrets import MemorySecretStore
from jangobrain.sources import ForbiddenSource, SourceRepository

PHOTOS = {"photos": [
    {"id": "pv-1", "filename": "heron_marsh.jpg", "title": "Heron at dawn", "date": "2026-09-12", "location": "Lakeside Marsh",
     "subjects": ["Great Blue Heron"], "camera": "Synthetic R5", "lens": "600mm f/4", "keywords": ["heron", "dawn"], "trip": "Marsh Weekend",
     "secret_internal_path": "/vault/xx"},
    {"id": "pv-2", "filename": "heron_marsh.cr3", "title": "RAW original"},
]}


def client(handler):
    return PhotoVaultClient("http://pv", httpx.Client(base_url="http://pv", transport=httpx.MockTransport(handler)))


def test_raw_and_catalog_extensions_detected():
    for n in ("a.CR3", "b.nef", "c.ARW", "d.dng", "Catalog.lrcat", "x.lrdata"):
        assert is_raw(n)
    assert not is_raw("final.jpg")


def test_search_returns_only_final_images_and_whitelisted_fields():
    c = client(lambda r: httpx.Response(200, json=PHOTOS))
    out = c.search("heron")
    assert out["available"] and [p["id"] for p in out["photos"]] == ["pv-1"]
    assert "secret_internal_path" not in out["photos"][0] and out["photos"][0]["subjects"] == ["Great Blue Heron"]


def test_photovault_down_degrades_gracefully():
    def boom(r):
        raise httpx.ConnectError("refused")
    out = client(boom).search("heron")
    assert out["available"] is False and "not reachable" in out["note"] and out["photos"] == []
    assert client(lambda r: httpx.Response(500)).search("x")["available"] is False


def test_brain_photos_scope_becomes_evidence_and_unconfigured_is_graceful(settings):
    c = Connectors(settings, MemorySecretStore())
    assert c.search_photos("heron")["available"] is False
    notes = []
    assert c.live_search("heron", ["photos"], notes) == [] and any("not configured" in n for n in notes)
    c2 = Connectors(settings, MemorySecretStore(), photos=client(lambda r: httpx.Response(200, json=PHOTOS)))
    ev = c2.live_search("heron", ["photos"])
    assert ev[0].kind == "photo" and ev[0].sources[0].source_id == "photovault:pv-1" and ev[0].scope == "photos"


def test_raw_files_cannot_enter_the_source_repository(settings, conn, tmp_path):
    repo = SourceRepository(settings, conn)
    raw = tmp_path / "IMG_0001.CR3"
    raw.write_bytes(b"raw sensor data")
    with pytest.raises(ForbiddenSource):
        repo.capture_file(raw)
    cat = tmp_path / "Lightroom Catalog.lrcat"
    cat.write_bytes(b"sqlite")
    with pytest.raises(ForbiddenSource):
        repo.capture_file(cat)
    assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
    assert not any(settings.sources_dir.rglob("IMG_0001*"))


def test_upload_of_raw_is_rejected_with_415(settings):
    from fastapi.testclient import TestClient
    from jangobrain.api.app import create_app
    from jangobrain.auth import ensure_tokens, token_name
    st = MemorySecretStore()
    ensure_tokens(st)
    with TestClient(create_app(settings, st)) as c:
        r = c.post("/v1/capture/file", headers={"Authorization": f"Bearer {st.get(token_name('capture'))}"}, files={"file": ("IMG_1.NEF", b"raw")})
        assert r.status_code == 415
