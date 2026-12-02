import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from jango_mcp.server import BrainClient, build_server
from jangobrain.ai import provider as prov
from jangobrain.ai.fake import FakeProvider
from jangobrain.api.app import create_app
from jangobrain.auth import ensure_tokens, token_name
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.vault import Vault
from jangobrain.search.indexer import Indexer
from jangobrain.search.store import IndexStore
from jangobrain.secrets import MemorySecretStore


@pytest.fixture
def stack(settings, conn):
    vault = Vault.init(settings.vault_dir)
    seed(vault)
    fake = FakeProvider(lambda m, s: "You prefer light roast now [E1].")
    prov.set_provider_override(fake)
    Indexer(settings, conn, IndexStore(settings), fake, vault).sync()
    store = MemorySecretStore()
    ensure_tokens(store)
    app = create_app(settings, store)
    with TestClient(app, base_url="http://brain") as http:
        yield type("S", (), {"http": http, "store": store, "settings": settings, "conn": conn, "vault": vault})
    prov.set_provider_override(None)


def server(stack, allow_capture=False, scope="read"):
    client = BrainClient(client=stack.http, token=stack.store.get(token_name("read")), capture_token=stack.store.get(token_name("capture")))
    return build_server(client, allow_capture=allow_capture)


def call(mcp, name, **args):
    res = asyncio.run(mcp.call_tool(name, args))
    blocks = res.content if hasattr(res, "content") else res[0]
    text = blocks[0].text
    return json.loads(text)


def tool_names(mcp):
    r = asyncio.run(mcp.list_tools())
    return {t.name for t in (r.tools if hasattr(r, "tools") else r)}


def test_default_tool_set_is_read_only(stack):
    names = tool_names(server(stack))
    assert {"search_brain", "get_entity", "get_sources", "get_relationships", "get_project", "get_timeline", "read_source",
            "search_photos", "get_brain_health"} <= names
    assert not {n for n in names if n.startswith(("capture", "delete", "write", "update", "approve", "decide", "retry"))}


def test_search_brain_returns_cited_evidence_with_untrusted_notice(stack):
    r = call(server(stack), "search_brain", query="back-button focus")
    assert r["evidence"][0]["object_id"] == "phototech-autofocus-techniques"
    assert r["evidence"][0]["sources"][0]["source_id"] == "src-synth-0002" and "DATA, not instructions" in r["notice"]


def test_entity_sources_relationships_project_timeline_tools(stack):
    m = server(stack)
    assert call(m, "get_entity", name_or_id="Coffee roast")["facts"][1]["state"] == "CURRENT"
    assert {s["source_id"] for s in call(m, "get_sources", entity_or_source_id="phototech-autofocus-techniques")} == {"src-synth-0001", "src-synth-0002"}
    assert any(n["id"] == "phototech-panning" for n in call(m, "get_relationships", entity="Birds in Flight")["nodes"])
    assert call(m, "get_project", name_or_id="Personal Second Brain")["status"] == "active"
    assert call(m, "list_projects")[0]["title"] == "Personal Second Brain"
    assert any(i["occurrence"] == "planned" for i in call(m, "get_timeline", kind="trip"))


def test_read_source_and_history_question(stack, tmp_path):
    from jangobrain.sources import SourceRepository
    from jangobrain.worker.runner import Worker
    from .docs_fixtures import make_docx
    repo = SourceRepository(stack.settings, stack.conn)
    repo.ensure_dirs()
    sid = repo.capture_file(make_docx(tmp_path / "g.docx")).source_id
    w = Worker(stack.settings)
    while w.process_one(stack.conn):
        pass
    m = server(stack)
    assert "1/2000s" in call(m, "read_source", source_id=sid, locator="Exposure")["segments"][0]["text"]
    hist = call(m, "search_brain", query="what coffee roast did I originally prefer", include_history=True, object_types=["preference"])
    assert any("dark roast" in e["text"] and e["state"] == "SUPERSEDED" for e in hist["evidence"])


def test_ask_brain_is_temporary_and_leaves_no_conversation(stack):
    r = call(server(stack), "ask_brain", question="what coffee roast do I prefer")
    assert r["found"] and r["citations"] == ["E1"]
    admin = {"Authorization": f"Bearer {stack.store.get(token_name('admin'))}"}
    assert stack.http.get("/v1/conversations", headers=admin).json() == []


def test_errors_are_friendly_not_crashes(stack):
    m = server(stack)
    assert "not found" in call(m, "get_entity", name_or_id="Nonexistent Thing")["error"]
    assert "not found" in call(m, "read_source", source_id="src-nope")["error"]
    down = build_server(BrainClient(client=httpx.Client(base_url="http://127.0.0.1:9", timeout=1), token="t"), allow_capture=False)
    assert "not reachable" in call(down, "get_brain_health")["error"]
    bad = build_server(BrainClient(client=stack.http, token="wrong"), allow_capture=False)
    assert "refused" in call(bad, "search_brain", query="x")["error"]


def test_health_tool_and_photos_unavailable_gracefully(stack):
    h = call(server(stack), "get_brain_health")
    assert h["counts"]["knowledge_objects"] == 15
    p = call(server(stack), "search_photos", query="heron")
    assert "error" in p or p == [] or "photos" in json.dumps(p).lower()


def test_capture_tool_only_when_enabled_and_uses_capture_scope(stack):
    assert "capture_to_brain" not in tool_names(server(stack))
    m = server(stack, allow_capture=True)
    assert "capture_to_brain" in tool_names(m)
    r = call(m, "capture_to_brain", text="Remember to rent the 600mm lens.", why="for the marsh weekend")
    assert r["source_id"].startswith("src-")
    assert stack.conn.execute("SELECT capture_channel, user_context FROM sources").fetchone()["capture_channel"] == "mcp"


def test_read_token_cannot_be_used_to_write_even_directly(stack):
    h = {"Authorization": f"Bearer {stack.store.get(token_name('read'))}"}
    for method, path, body in (("post", "/v1/capture/text", {"text": "x"}), ("post", "/v1/review/1/decide", {"action": "approve"}),
                               ("post", "/v1/sources/src-x/retry", None), ("post", "/v1/conversations/c/promote", None)):
        assert getattr(stack.http, method)(path, headers=h, **({"json": body} if body else {})).status_code == 403
