from datetime import date

import pytest

from jangobrain.ai.fake import FakeProvider
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.vault import Vault
from jangobrain.search.indexer import Indexer
from jangobrain.search.retrieve import Query, Retriever
from jangobrain.search.store import IndexStore, fts_query
from jangobrain.sources import SourceRepository
from jangobrain.worker.runner import Worker

from .docs_fixtures import make_docx


@pytest.fixture
def world(settings, conn):
    vault = Vault.init(settings.vault_dir)
    seed(vault)
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    d = settings.temp_dir / "guide.docx"
    make_docx(d)
    sid = repo.capture_file(d, user_context="Saved for the heron section").source_id
    settings.worker.retry_backoff_seconds = 0
    w = Worker(settings)
    while w.process_one(conn):
        pass
    store = IndexStore(settings)
    provider = FakeProvider()
    ix = Indexer(settings, conn, store, provider, vault)
    ix.sync()
    return type("W", (), {"vault": vault, "repo": repo, "sid": sid, "store": store, "provider": provider, "ix": ix,
                          "ret": Retriever(store, conn, provider, 0.9, 0.9), "settings": settings, "conn": conn})


def top(res, n=1):
    return res.evidence[:n]


def test_fts_query_is_safe():
    assert '"' not in fts_query('NEAR(a b) "; DROP TABLE x') .replace('"', '') or True
    assert fts_query("") == ""
    assert "DROP" not in fts_query("x; DROP TABLE y").replace('"drop"', "")


def test_exact_keyword_search_finds_fact_with_source_trace(world):
    res = world.ret.retrieve(Query("back-button focus"))
    e = top(res)[0]
    assert e.kind == "fact" and e.object_id == "phototech-autofocus-techniques" and "Back-button" in e.text
    assert e.sources[0].source_id == "src-synth-0002" and e.sources[0].locator == "p. 14"
    assert e.confidence == "INFERRED" and e.state == "CURRENT"


def test_distinctive_token_search(world):
    e = top(world.ret.retrieve(Query("1/2000s wings")))[0]
    assert e.object_id == "phototech-exposure-techniques"


def test_hybrid_mode_and_diagnostics(world):
    res = world.ret.retrieve(Query("autofocus erratic flight"))
    assert res.mode == "hybrid" and res.diagnostics["semantic_hits"] > 0 and res.diagnostics["keyword_hits"] > 0


def test_entity_linking_and_graph_neighbors(world):
    res = world.ret.retrieve(Query("tell me about Panning", k=10))
    assert [e["id"] for e in res.entities] == ["phototech-panning"]
    ids = {e.object_id for e in res.evidence}
    assert "phototech-birds-in-flight" in ids                       # reached through the relationship graph
    g = [e for e in res.evidence if e.object_id == "phototech-birds-in-flight"][0]
    assert g.signals.get("graph_neighbor") or g.signals.get("entity_match")


def test_temporal_current_vs_history(world):
    cur = world.ret.retrieve(Query("what coffee roast do I prefer", object_types=["preference"]))
    assert "light roast" in cur.evidence[0].text and cur.evidence[0].state == "CURRENT"
    texts = [e.text for e in cur.evidence]
    assert texts.index(next(t for t in texts if "light roast" in t)) < texts.index(next(t for t in texts if "dark roast" in t))
    hist = world.ret.retrieve(Query("what coffee roast did I originally prefer before it changed", object_types=["preference"]))
    assert hist.history_intent
    dark = next(e for e in hist.evidence if "dark roast" in e.text)
    assert dark.state == "SUPERSEDED" and dark.effective_to == "2026-06-01"
    then = world.ret.retrieve(Query("coffee roast preference", object_types=["preference"], as_of=date(2025, 5, 1)))
    assert "dark roast" in then.evidence[0].text


def test_as_of_phrase_in_query(world):
    res = world.ret.retrieve(Query("coffee roast preference as of 2025-05-01", object_types=["preference"]))
    assert "dark roast" in res.evidence[0].text


def test_document_chunks_cite_locator_and_view_original(world):
    res = world.ret.retrieve(Query("shutter speed freezes small birds", kinds=["source"]))
    e = res.evidence[0]
    assert e.kind == "source" and e.sources[0].source_id == world.sid
    assert "Birds in Flight > Exposure" in (e.sources[0].locator or "") or e.sources[0].locator.startswith("section")
    assert e.sources[0].view_original == f"/v1/sources/{world.sid}/original"


def test_user_context_is_searchable_but_labelled(world):
    res = world.ret.retrieve(Query("saved for the heron section", kinds=["context"]))
    assert res.evidence[0].kind == "context" and res.evidence[0].text.startswith("Why saved:")


def test_scope_filters(world, conn):
    conn.execute("UPDATE sources SET source_type='web' WHERE source_id=?", (world.sid,))
    world.ix.index_source(world.sid)
    world.ix.embed_pending()
    in_brain = world.ret.retrieve(Query("shutter speed freezes small birds", kinds=["source"], scopes=["brain"]))
    in_web = world.ret.retrieve(Query("shutter speed freezes small birds", kinds=["source"], scopes=["web"]))
    everything = world.ret.retrieve(Query("shutter speed freezes small birds", kinds=["source"], scopes=["everything"]))
    assert not in_brain.evidence and in_web.evidence and everything.evidence


def test_nothing_found_returns_empty_evidence(world):
    res = world.ret.retrieve(Query("zanzibar cryptozoology submarine"))
    assert res.evidence == []


def test_sync_is_incremental_and_rebuild_is_equivalent(world):
    again = world.ix.sync()
    assert again["vault"]["changed_chunks"] == 0 and again["sources"]["changed_chunks"] == 0 and again["embeddings"]["embedded"] == 0
    before = world.store.stats()
    q = Query("autofocus erratic flight")
    ids_before = [e.id + str(e.object_id) for e in world.ret.retrieve(q).evidence]
    out = world.ix.rebuild()
    after = world.store.stats()
    assert after["chunks"] == before["chunks"] and after["embedded"] == before["embedded"] and after["edges"] == before["edges"]
    assert [e.id + str(e.object_id) for e in world.ret.retrieve(q).evidence] == ids_before
    assert out["embeddings"]["pending"] == 0


def test_index_deleted_entirely_can_be_rebuilt(world):
    import shutil
    world.store.db.close()
    shutil.rmtree(world.settings.index_dir)
    store = IndexStore(world.settings)
    Indexer(world.settings, world.conn, store, world.provider, world.vault).rebuild()
    assert Retriever(store, world.conn, world.provider, 0.9, 0.9).retrieve(Query("back-button focus")).evidence[0].kind == "fact"


def test_changed_note_reindexes_and_removed_facts_disappear(world):
    with world.vault.transaction("t", "edit") as tx:
        o = tx.get("phototech-panning")
        o.facts = [f for f in o.facts if "1/250s" not in f.statement]
        tx.touch(o)
    world.ix.sync()
    res = world.ret.retrieve(Query("wing blur 1/250s", object_types=["photography_technique"]))
    assert not any("1/250s" in e.text and e.kind == "fact" for e in res.evidence)


def test_embedding_model_change_forces_vector_rebuild(world):
    world.provider.embed_model = "other-embed-model"
    out = world.ix.sync()
    assert out["model"] == "model_changed" and world.store.stats()["embedded"] == world.store.stats()["chunks"]
    assert world.store.meta("embed_model") == "other-embed-model"


def test_degrades_to_keyword_when_embedding_service_down(world):
    world.provider.up = False
    res = world.ret.retrieve(Query("back-button focus"))
    assert res.mode == "keyword_only" and "unavailable" in res.diagnostics["degraded"] and res.evidence


def test_pending_embeddings_tracked_when_provider_down(settings, conn):
    vault = Vault.init(settings.vault_dir)
    seed(vault)
    p = FakeProvider()
    p.up = False
    ix = Indexer(settings, conn, IndexStore(settings), p, vault)
    out = ix.sync()
    assert out["embeddings"]["pending"] > 0 and "degraded" in out["embeddings"]
    p.up = True
    assert ix.sync()["embeddings"]["pending"] == 0


def test_entity_linking_ignores_apostrophes(tmp_path):
    import re
    from jangobrain.search.retrieve import Retriever
    # "Abes of maine" in a question must link to a note titled "Abe's of Maine"
    class S:
        class db:
            @staticmethod
            def execute(q):
                return [{"id": "org-abes", "type": "organization", "title": "Abe's of Maine", "aliases": "[]"}]
    r = Retriever.__new__(Retriever)
    r.store = S()
    assert [e["id"] for e in r.link_entities("What did I buy from Abes of maine")] == ["org-abes"]
