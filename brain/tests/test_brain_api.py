import json

import pytest
from fastapi.testclient import TestClient

from jangobrain import review
from jangobrain.ai import provider as prov
from jangobrain.ai.fake import FakeProvider
from jangobrain.api.app import create_app
from jangobrain.auth import ensure_tokens, token_name
from jangobrain.brain.ask import NOT_FOUND
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.vault import Vault
from jangobrain.search.indexer import Indexer
from jangobrain.search.store import IndexStore
from jangobrain.secrets import MemorySecretStore
from jangobrain.worker.runner import Worker


@pytest.fixture
def env(settings, conn):
    vault = Vault.init(settings.vault_dir)
    seed(vault)
    fake = FakeProvider(lambda m, s: "You now prefer light roast coffee [E1].")
    prov.set_provider_override(fake)
    Indexer(settings, conn, IndexStore(settings), fake, vault).sync()
    store = MemorySecretStore()
    ensure_tokens(store)
    with TestClient(create_app(settings, store)) as c:
        c.headers.update({"Authorization": f"Bearer {store.get(token_name('admin'))}"})
        yield type("E", (), {"c": c, "fake": fake, "vault": vault, "settings": settings, "conn": conn})
    prov.set_provider_override(None)


def sse(resp):
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


def test_ask_streams_evidence_then_answer_with_citations_and_stores_conversation(env):
    ev = sse(env.c.post("/v1/ask", json={"question": "what coffee roast do I prefer"}))
    types = [e["type"] for e in ev]
    assert types[0] == "conversation" and types[1] == "evidence" and "token" in types and types[-1] == "done"
    done = ev[-1]
    assert done["found"] and done["citations"] == ["E1"] and done["confidence"]["level"] in ("high", "medium", "low")
    assert any("roast" in e["text"].lower() for e in ev[1]["evidence"])
    conv = env.c.get(f"/v1/conversations/{ev[0]['id']}").json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"] and conv["messages"][1]["evidence"]


def test_follow_up_continues_same_conversation_with_history(env):
    cid = sse(env.c.post("/v1/ask", json={"question": "coffee roast preference"}))[0]["id"]
    sse(env.c.post("/v1/ask", json={"question": "and before that?", "conversation_id": cid}))
    assert len(env.c.get(f"/v1/conversations/{cid}").json()["messages"]) == 4
    assert any("coffee roast preference" in m["content"] for m in env.fake.calls[-1]["messages"])


def test_unanswerable_question_says_so_and_never_calls_the_model(env):
    n = len(env.fake.calls)
    ev = sse(env.c.post("/v1/ask", json={"question": "zanzibar cryptozoology submarine passport"}))
    done = ev[-1]
    assert done["found"] is False and done["answer"] == NOT_FOUND and done["citations"] == []
    assert len(env.fake.calls) == n                                          # nothing to ground an answer on: no generation at all


def test_temporary_chat_leaves_no_trace(env):
    before = {"jobs": env.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], "runs": len(env.vault.list_runs()),
              "sources": env.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], "review": len(review.list_items(env.conn, None))}
    ev = sse(env.c.post("/v1/ask", json={"question": "what coffee roast do I prefer", "temporary": True}))
    assert ev[0]["type"] == "evidence" and ev[-1]["found"]                    # answers normally, but...
    assert not any(e["type"] == "conversation" for e in ev)
    assert env.c.get("/v1/conversations").json() == []
    assert env.c.post("/v1/ask", json={"question": "x", "temporary": True, "conversation_id": "conv-1"}).status_code == 200  # id ignored
    after = {"jobs": env.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], "runs": len(env.vault.list_runs()),
             "sources": env.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], "review": len(review.list_items(env.conn, None))}
    assert after == before
    stores = env.settings.sqlite_dir / "conversations.db"
    import sqlite3
    assert sqlite3.connect(stores).execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0


def test_promotion_captures_only_user_statements_with_provenance(env):
    cid = sse(env.c.post("/v1/ask", json={"question": "I decided to keep LanceDB as the index"}))[0]["id"]
    jid = env.c.post(f"/v1/conversations/{cid}/promote").json()["job_id"]
    w = Worker(env.settings)
    while w.process_one(env.conn):
        pass
    row = env.conn.execute("SELECT * FROM sources WHERE capture_channel='conversation'").fetchone()
    assert row["original_location"] == f"conversation:{cid}"
    text = (env.settings.sources_dir / row["repo_path"]).read_text()
    assert "I decided to keep LanceDB" in text and "light roast" not in text     # assistant output is never promoted
    assert env.c.get(f"/v1/conversations/{cid}").json()["promoted_source_id"] == row["source_id"]


def test_entity_by_title_with_history_and_backlinks(env):
    e = env.c.get("/v1/entities/Coffee roast").json()
    assert e["id"] == "pref-coffee-roast" and len(e["facts"]) == 2
    assert [f["statement"] for f in env.c.get("/v1/entities/Coffee roast?include_history=false").json()["facts"]] == ["Prefers light roast coffee."]
    panning = env.c.get("/v1/entities/phototech-panning").json()
    assert {b["id"] for b in panning["backlinks"]} >= {"phototech-birds-in-flight"}
    assert env.c.get("/v1/entities/Nonexistent Thing").status_code == 404


def test_relationships_and_sources(env):
    g = env.c.get("/v1/entities/phototech-birds-in-flight/relationships?depth=2").json()
    assert {n["id"] for n in g["nodes"]} >= {"phototech-panning", "phototech-autofocus-techniques", "phototech-exposure-techniques"}
    assert any(e["type"] == "uses" for e in g["edges"])
    srcs = env.c.get("/v1/entities/phototech-autofocus-techniques/sources").json()
    assert {s["source_id"] for s in srcs} == {"src-synth-0001", "src-synth-0002"} and srcs[0]["locators"]


def test_project_intelligence(env):
    p = env.c.get("/v1/projects/Personal Second Brain").json()
    assert p["status"] == "active" and p["key_decisions"][0]["title"] == "Vector store choice" and p["next_actions"]
    assert env.c.get("/v1/projects/Coffee roast").status_code == 404           # not a project
    assert [x["id"] for x in env.c.get("/v1/projects?status=active").json()] == ["proj-personal-second-brain"]


def test_timeline_distinguishes_plans_from_events_that_happened(env):
    tl = env.c.get("/v1/timeline").json()
    trip = next(i for i in tl if i["kind"] == "trip")
    assert trip["occurrence"] == "planned" and trip["date"] == "2030-11-07"
    assert any(i["kind"] == "decision" and i["occurrence"] == "confirmed" for i in tl)
    assert any(i["kind"] == "change" and "dark roast" in i["title"] for i in tl)
    assert [i["kind"] for i in env.c.get("/v1/timeline?kind=trip").json()] == ["trip"]


def test_read_source_text(env, tmp_path):
    from .docs_fixtures import make_docx
    from jangobrain.sources import SourceRepository
    repo = SourceRepository(env.settings, env.conn)
    repo.ensure_dirs()
    sid = repo.capture_file(make_docx(tmp_path / "g.docx")).source_id
    w = Worker(env.settings)
    while w.process_one(env.conn):
        pass
    r = env.c.get(f"/v1/read/{sid}?locator=Exposure").json()
    assert r["segments"] and "1/2000s" in r["segments"][0]["text"] and r["view_original"].endswith("/original")


def test_dashboard_and_health(env):
    d = env.c.get("/v1/dashboard").json()
    assert d["projects"][0]["title"] == "Personal Second Brain" and d["recent_knowledge"] and "needs_review" in d
    h = env.c.get("/v1/brain-health").json()
    assert h["counts"]["knowledge_objects"] == 15 and h["counts"]["relationships"] > 5
    codes = {i["code"] for i in h["issues"]}
    assert {"worker_down", "no_snapshot"} <= codes and h["status"] == "error"
    assert h["disk"]["free_gb"] > 0 and h["index"]["chunks"] > 0


def test_review_decision_endpoint_validates(env):
    rid = review.create_item(env.conn, "new_entity", "New topic: X", "s", payload={"entity": {"id": None, "name": "X", "type": "topic", "aliases": []},
                                                                                  "facts": []})
    assert env.c.post(f"/v1/review/{rid}/decide", json={"action": "bogus"}).status_code == 400
    assert env.c.post(f"/v1/review/{rid}/decide", json={"action": "reject"}).json()["status"] == "rejected"
    assert env.c.post(f"/v1/review/{rid}/decide", json={"action": "reject"}).status_code == 400


@pytest.mark.parametrize("method,path", [("post", "/v1/search"), ("post", "/v1/ask"), ("get", "/v1/entities/x"), ("get", "/v1/timeline"),
                                          ("get", "/v1/projects"), ("get", "/v1/dashboard"), ("get", "/v1/brain-health"),
                                          ("get", "/v1/conversations"), ("post", "/v1/review/1/decide"), ("get", "/v1/read/src-x")])
def test_brain_endpoints_require_admin_token(env, method, path):
    env.c.headers.pop("Authorization")
    assert getattr(env.c, method)(path).status_code == 401


def test_grouped_and_adjacent_citations_are_parsed_and_fabricated_ids_dropped():
    from jangobrain.brain.ask import _cited
    from jangobrain.search.retrieve import EvidenceItem
    ev = [EvidenceItem(id=f"E{i}", kind="fact", text="x") for i in (1, 2, 3)]
    assert _cited("A [E1, E3]. B [E2][E1] C [E9]", ev) == ["E1", "E3", "E2"]
    assert _cited("no citations", ev) == []


def test_did_i_go_questions_carry_the_not_confirmed_note_for_bookings(env):
    ev = sse(env.c.post("/v1/ask", json={"question": "when did i go on the marsh weekend trip", "temporary": True}))
    assert "nothing confirming that the trip actually took place" in ev[-1]["answer"]
    other = sse(env.c.post("/v1/ask", json={"question": "what coffee roast do I prefer", "temporary": True}))
    assert "nothing confirming" not in other[-1]["answer"]


# ---------- "Did you take this trip?" ----------
@pytest.fixture
def past_trip(env):
    from datetime import date
    with env.vault.transaction("t", "past trip") as tx:
        tx.create("trip", "Boston trip Aug 2026", id="trip-boston-aug-2026", tags=[], trip_status="booked", start_date=date(2026, 8, 27), end_date=date(2026, 8, 30))
    Indexer(env.settings, env.conn, IndexStore(env.settings), env.fake, env.vault).sync()
    return "trip-boston-aug-2026"


def test_only_past_unconfirmed_trips_are_offered_for_confirmation(env, past_trip):
    d = env.c.get("/v1/dashboard").json()
    assert [t["id"] for t in d["confirm_trips"]] == [past_trip]          # the synthetic Nov-2030 'planned' trip is still in the future


def test_confirming_a_trip_is_recorded_as_a_user_stated_fact_and_changes_answers(env, past_trip):
    q = {"question": "when did i go to boston", "temporary": True}
    assert "nothing confirming" in sse(env.c.post("/v1/ask", json=q))[-1]["answer"]
    admin = env.c.headers["Authorization"]
    out = env.c.post(f"/v1/trips/{past_trip}/outcome", json={"outcome": "completed"}).json()
    assert out["trip_status"] == "completed" and out["run_id"]
    trip = env.vault.get(past_trip)
    f = trip.facts[0]
    assert f.origin.value == "user_stated" and f.confidence.value == "CONFIRMED" and "took this trip (2026-08-27 to 2026-08-30)" in f.statement
    assert env.vault.view_changes(out["run_id"])["actor"] == "user"
    assert env.c.get("/v1/dashboard").json()["confirm_trips"] == []
    assert any(i["kind"] == "trip" and i["occurrence"] == "confirmed" for i in env.c.get("/v1/timeline?kind=trip").json() if i["title"].startswith("Boston"))
    w = Worker(env.settings)
    while w.process_one(env.conn):
        pass
    assert "nothing confirming" not in sse(env.c.post("/v1/ask", json=q))[-1]["answer"]


def test_trip_outcome_validation_and_authorization(env, past_trip):
    assert env.c.post(f"/v1/trips/{past_trip}/outcome", json={"outcome": "maybe"}).status_code == 400
    assert env.c.post("/v1/trips/pref-coffee-roast/outcome", json={"outcome": "completed"}).status_code == 400
    assert env.c.post("/v1/trips/nope/outcome", json={"outcome": "completed"}).status_code == 404
    assert env.c.post(f"/v1/trips/{past_trip}/outcome", json={"outcome": "cancelled"}).json()["trip_status"] == "cancelled"
    assert env.vault.get(past_trip).facts[0].statement == "You confirmed this trip did not take place."


# ---------- warranty renewal reminders ----------
@pytest.fixture
def warranties(env):
    from datetime import date, timedelta
    t = date.today()
    with env.vault.transaction("t", "warranties") as tx:
        tx.create("warranty", "TV warranty", id="warranty-tv", tags=[], provider="Costco", warranty_status="active", end_date=t + timedelta(days=20))
        tx.create("warranty", "Fridge warranty", id="warranty-fridge", tags=[], warranty_status="active", end_date=t + timedelta(days=400))
        tx.create("warranty", "Old warranty", id="warranty-old", tags=[], warranty_status="renewed", end_date=t - timedelta(days=5))
    Indexer(env.settings, env.conn, IndexStore(env.settings), env.fake, env.vault).sync()


def test_only_active_warranties_ending_soon_are_offered(env, warranties):
    assert [w["id"] for w in env.c.get("/v1/dashboard").json()["renewals"]] == ["warranty-tv"]


def test_warranty_answers_are_recorded_and_snooze_hides(env, warranties):
    assert env.c.post("/v1/warranties/warranty-tv/outcome", json={"outcome": "snooze"}).status_code == 200
    assert env.c.get("/v1/dashboard").json()["renewals"] == []
    assert env.c.post("/v1/warranties/warranty-tv/outcome", json={"outcome": "renewed"}).json()["outcome"] == "renewed"
    assert env.c.post("/v1/warranties/warranty-tv/outcome", json={"outcome": "bogus"}).status_code == 400
    assert env.c.post("/v1/warranties/pref-coffee-roast/outcome", json={"outcome": "renewed"}).status_code == 400


# ---------- "next ..." questions only see future-dated records ----------
def test_next_questions_get_a_code_filtered_upcoming_list(env, past_trip):
    from datetime import date, timedelta
    with env.vault.transaction("t", "future trip") as tx:
        tx.create("trip", "Lisbon trip", id="trip-lisbon-next", tags=[], trip_status="booked", start_date=date.today() + timedelta(days=20), end_date=date.today() + timedelta(days=25))
    Indexer(env.settings, env.conn, IndexStore(env.settings), env.fake, env.vault).sync()
    evs = next(e for e in sse(env.c.post("/v1/ask", json={"question": "when is my next flight", "temporary": True})) if e["type"] == "evidence")["evidence"]
    up = [e for e in evs if e["title"].startswith("Upcoming")]
    assert up and "Lisbon trip" in up[0]["text"] and "Boston trip Aug 2026" not in up[0]["text"]
    other = next(e for e in sse(env.c.post("/v1/ask", json={"question": "what coffee roast do I prefer", "temporary": True})) if e["type"] == "evidence")["evidence"]
    assert not any(e["title"].startswith("Upcoming") for e in other)


# ---------- entity-resolution items offer notes created after they were queued ----------
def test_resolution_items_list_fresh_candidates_and_accept_any_same_kind_note(env):
    from jangobrain import review
    from jangobrain.processor.apply import decide
    with env.vault.transaction("t", "orgs") as tx:
        tx.create("organization", "Globex Electric Company", id="org-globex-electric", tags=[], org_kind="company")
    mention = {"id": None, "name": "Globex", "type": "organization", "aliases": [], "domain": "travel"}
    fact = {"statement": "Globex sent a receipt.", "basis": "stated", "confidence": "OBSERVED", "origin": "ai_extracted", "effective_from": None,
            "evidence": {"source_id": "src-x", "source_type": "email", "source_title": "t", "location": "l", "captured_at": "2026-01-01T00:00:00+00:00",
                         "locator": "body", "extracted_at": "2026-01-01T00:00:00+00:00", "confidence": 0.9, "processing_version": "t", "excerpt": "e"}, "score": 0.9}
    iid = review.create_item(env.conn, "entity_resolution", "Is 'Globex' an existing organization?", payload={"mention": mention, "candidates": [], "facts": [fact]})
    with env.vault.transaction("t", "later") as tx:                              # created AFTER the item was queued
        tx.create("organization", "Globex Airlines", id="org-globex-airlines", tags=[], org_kind="airline")
    item = next(i for i in env.c.get("/v1/review").json() if i["id"] == iid)
    assert "org-globex-airlines" in {c["id"] for c in item["payload"]["candidates"]}
    out = decide(env.settings, env.conn, iid, {"action": "merge", "merge_into": "org-globex-airlines"})
    assert out["status"] == "approved"


# ---------- "what did I buy from X": facts extracted from X's own documents are offered ----------
def test_facts_from_the_same_documents_as_the_entity_are_included(env):
    from jangobrain.knowledge.models import Confidence, Evidence, Origin
    from jangobrain.knowledge.temporal import add_fact

    def ev(tx):
        return [Evidence(source_id="src-order1", source_type="email", source_title="Proof of Purchase", location="email:x", captured_at="2026-01-01T00:00:00+00:00",
                         locator="email body", extracted_at="2026-01-01T00:00:00+00:00", confidence=0.9, processing_version="t", excerpt="e", run_id=tx.run_id)]
    with env.vault.transaction("t", "order") as tx:
        shop = tx.create("organization", "Zenith Photo's", id="org-zenith", tags=[], aliases=[], org_kind="retailer")
        add_fact(shop, "Zenith Photo's processed order Z1.", confidence=Confidence.OBSERVED, origin=Origin.AI_EXTRACTED, evidence=ev(tx), run_id=tx.run_id)
        lens = tx.create("product", "Quantum 85mm lens", id="product-quantum-lens", tags=[])
        add_fact(lens, "The Quantum 85mm lens was ordered at $1,299.00.", confidence=Confidence.OBSERVED, origin=Origin.AI_EXTRACTED, evidence=ev(tx), run_id=tx.run_id)
    Indexer(env.settings, env.conn, IndexStore(env.settings), env.fake, env.vault).sync()
    evs = next(e for e in sse(env.c.post("/v1/ask", json={"question": "what did I buy from Zenith Photos", "temporary": True})) if e["type"] == "evidence")["evidence"]
    assert any("Quantum 85mm lens was ordered" in e["text"] for e in evs)


# ---------- covers / photos ----------
def test_collection_lists_albums_and_serves_only_vault_images(env):
    (env.settings.vault_dir / "10_Entertainment" / "Vinyl").mkdir(parents=True, exist_ok=True)
    cover = env.settings.vault_dir / "10_Entertainment" / "Vinyl" / "c.jpg"
    cover.write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
    with env.vault.transaction("t", "album") as tx:
        tx.create("album", "Band - Record", id="album-x", tags=[], artists=["Band"], release_year=1999, cover="c.jpg")
        tx.create("album", "Band - NoCover", id="album-y", tags=[], artists=["Band"], cover="../../../../etc/passwd")
    rows = env.c.get("/v1/collection?q=band").json()
    assert {r["id"]: bool(r["image"]) for r in rows} == {"album-x": True, "album-y": False}
    assert env.c.get("/v1/media/album-x").content.startswith(b"\xff\xd8")
    assert env.c.get("/v1/media/album-y").status_code == 404 and env.c.get("/v1/media/nope").status_code == 404


def test_a_purchase_shows_the_picture_of_its_product(env):
    (env.settings.vault_dir / "04_Photography" / "_images").mkdir(parents=True, exist_ok=True)
    (env.settings.vault_dir / "04_Photography" / "_images" / "cam.jpg").write_bytes(b"\xff\xd8\xff\xe0fake")
    with env.vault.transaction("t", "gear") as tx:
        tx.create("equipment", "Test camera body", id="equip-test-cam", tags=[], kind="camera", image="_images/cam.jpg")
        tx.create("purchase", "Order 1 (Test camera body)", id="purchase-test-1", tags=[], product="equip-test-cam", vendor="Shop")
    assert env.c.get("/v1/media/purchase-test-1").status_code == 200


def test_user_can_add_a_picture_to_a_purchase(env):
    import io

    from PIL import Image
    with env.vault.transaction("t", "p") as tx:
        tx.create("purchase", "Order of a cable", id="purchase-cable", tags=[], vendor="B&H")
    buf = io.BytesIO()
    Image.new("RGB", (2400, 1800), (10, 120, 110)).save(buf, "PNG")
    r = env.c.post("/v1/media/purchase-cable", files={"file": ("cable.png", buf.getvalue(), "image/png")})
    assert r.status_code == 200 and r.json()["field"] == "image"
    img = Image.open(io.BytesIO(env.c.get("/v1/media/purchase-cable").content))
    assert img.format == "JPEG" and max(img.size) <= 1200
    assert env.c.post("/v1/media/purchase-cable", files={"file": ("x.txt", b"not an image", "text/plain")}).status_code == 400
    assert env.c.post("/v1/media/nope", files={"file": ("a.png", buf.getvalue(), "image/png")}).status_code == 404


# ---------- audio inventory ----------
def _audio_env(env):
    with env.vault.transaction("t", "audio") as tx:
        tx.create("audio_equipment", "Test Turntable", id="audio-test-tt", tags=[], manufacturer="Acme", model="T1", kind="turntable", ownership_status="owned", playback_formats=["vinyl"])
        tx.create("audio_equipment", "Test Planned Amp", id="audio-test-amp", tags=[], manufacturer="Acme", model="A1", kind="amplifier", ownership_status="planned")
        tx.create("audio_system", "Test System", id="system-mcintosh-bw-two-channel", tags=[], system_status="planned", components=["audio-test-amp"])
        a = tx.create("album", "Band - Record", id="album-aud", tags=[], format="Vinyl (LP)")
        from jangobrain.knowledge.temporal import add_relationship
        from jangobrain.knowledge.models import Confidence as C
        add_relationship(a, "primary_playback_device", "audio-test-tt", confidence=C.CONFIRMED, note="t")


def test_audio_inventory_separates_owned_from_planned_and_counts_playback(env):
    _audio_env(env)
    rows = {r["id"]: r for r in env.c.get("/v1/audio").json()}
    assert rows["audio-test-tt"]["status"] == "owned" and rows["audio-test-tt"]["collection_count"] == 1
    assert rows["audio-test-amp"]["status"] == "planned"
    assert [r["id"] for r in env.c.get("/v1/audio?status=planned").json()] == ["audio-test-amp"]
    d = env.c.get("/v1/audio/audio-test-tt").json()
    assert d["collection_total"] == 1 and d["collection"][0]["id"] == "album-aud"
    assert env.c.get("/v1/audio/album-aud").status_code == 404                      # only audio equipment is served here
    sysv = env.c.get("/v1/audio/system").json()
    assert sysv["components"][0]["id"] == "audio-test-amp" and sysv["budget"]["known_total"] is None
    assert [r["id"] for r in env.c.get("/v1/collection?type=album&device=audio-test-tt").json()] == ["album-aud"]
    assert env.c.get("/v1/collection?type=album&device=audio-test-amp").json() == []


def test_audio_questions_get_a_code_built_inventory_with_planned_clearly_not_owned(env):
    _audio_env(env)
    evs = next(e for e in sse(env.c.post("/v1/ask", json={"question": "which turntable plays my vinyl", "temporary": True})) if e["type"] == "evidence")["evidence"]
    inv = next(e for e in evs if e["title"] == "Audio equipment inventory")["text"]
    assert "OWNED (1): Test Turntable" in inv and "PLANNED, NOT PURCHASED, NOT OWNED (1): Test Planned Amp" in inv and "no prices are recorded" in inv
    other = next(e for e in sse(env.c.post("/v1/ask", json={"question": "what coffee roast do I prefer", "temporary": True})) if e["type"] == "evidence")["evidence"]
    assert not any(e["title"] == "Audio equipment inventory" for e in other)


def test_plain_audio_inventory_questions_are_answered_by_code(env):
    _audio_env(env)
    ans = lambda q: next(e for e in sse(env.c.post("/v1/ask", json={"question": q, "temporary": True})) if e["type"] == "done")["answer"]
    assert "Test Planned Amp" in ans("what audio equipment am I planning to buy") and "Test Turntable" not in ans("what audio equipment am I planning to buy")
    assert "Test Turntable" in ans("which turntable plays my vinyl collection") and "1 vinyl records" in ans("which turntable plays my vinyl collection")
    assert "Test Turntable" in ans("what audio equipment do I currently own?") and "Test Planned Amp" not in ans("what audio equipment do I currently own?")
