"""Knowledge processor with a scripted AI provider: consolidation, resolution, conflicts, gate, review queue, rollback."""
import json

import pytest

from jangobrain import review
from jangobrain.ai import provider as prov
from jangobrain.ai.fake import FakeProvider
from jangobrain.knowledge import temporal
from jangobrain.knowledge.models import Confidence as C, Evidence, Origin
from jangobrain.knowledge.validate import validate_vault
from jangobrain.knowledge.vault import Vault
from jangobrain.processor import apply
from jangobrain.sources import SourceRepository
from jangobrain.worker.runner import Worker


class Script:
    """Scripted model: responds per task by schema title. Tests mutate .data between runs."""

    def __init__(self):
        self.data = {"Classification": {"doc_kind": "article", "primary_domain": "photography", "secondary_domains": [], "confidence": 0.9},
                     "Entities": {"entities": []}, "Facts": {"facts": []}, "Relationships": {"relationships": []},
                     "Consolidation": {"relation": "unrelated", "reason": "x"}}
        self.judgements: list[dict] = []

    def __call__(self, messages, schema):
        title = (schema or {}).get("title", "")
        if title == "Consolidation" and self.judgements:
            return json.dumps(self.judgements.pop(0))
        return json.dumps(self.data.get(title, {}))


@pytest.fixture
def lab(settings, conn, tmp_path):
    settings.processing.enabled = True
    settings.processing.min_facts_new_person = 1
    settings.processing.min_facts_new_entity = 1       # most tests use one fact per entity; the thin-entity rule has its own test
    settings.worker.retry_backoff_seconds = 0
    vault = Vault.init(settings.vault_dir)
    script = Script()
    fake = FakeProvider(script)
    prov.set_provider_override(fake)
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    n = {"i": 0}

    def ingest(text: str, title="Article", channel="api", context=None):
        n["i"] += 1
        res = repo.capture_text(text, title=f"{title} {n['i']}", user_context=context, channel=channel)
        w = Worker(settings)
        while w.process_one(conn):
            pass
        return res.source_id

    yield type("Lab", (), {"vault": vault, "script": script, "repo": repo, "ingest": ingest, "settings": settings, "conn": conn,
                           "fake": fake})
    prov.set_provider_override(None)


def ent(name, type_="photography_technique", segs=("s0001",)):
    return {"name": name, "type": type_, "aliases": [], "segment_ids": list(segs)}


def fact(entity, statement, basis="stated", seg="s0001", date=None):
    return {"entity": entity, "statement": statement, "basis": basis, "segment_id": seg, "effective_date": date}


def states(lab, sid):
    return {r["stage"]: r["status"] for r in lab.conn.execute("SELECT stage, status FROM source_stages WHERE source_id=?", (sid,))}


def test_high_confidence_facts_create_entity_note_with_full_provenance(lab):
    lab.script.data["Entities"] = {"entities": [ent("Panning")]}
    lab.script.data["Facts"] = {"facts": [fact("Panning", "Release the shutter at 1/250s for wing blur.")]}
    sid = lab.ingest("Panning: release at 1/250s for wing blur.")
    assert set(states(lab, sid).values()) == {"succeeded"} and lab.repo.get(sid)["processing_state"] == "processed"
    note = lab.vault.get("phototech-panning")
    f = note.facts[0]
    assert f.confidence == C.OBSERVED and f.origin == Origin.AI_EXTRACTED and f.run_id
    ev = f.evidence[0]
    assert ev.source_id == sid and ev.locator and ev.processing_version.startswith("proc-1/") and ev.excerpt
    assert lab.vault.get(sid).type == "source"                                    # source pointer note exists
    assert validate_vault(lab.vault) == []
    row = lab.conn.execute("SELECT * FROM processing_runs WHERE source_id=?", (sid,)).fetchone()
    assert row["status"] == "ok" and json.loads(row["stats_json"])["facts_added"] == 1
    assert lab.vault.view_changes(f.run_id)["actor"] == "processor"


def test_entity_centric_consolidation_across_sources(lab):
    lab.script.data["Entities"] = {"entities": [ent("Autofocus Techniques")]}
    lab.script.data["Facts"] = {"facts": [fact("Autofocus Techniques", "Use continuous AF with a wide zone for erratic flight.")]}
    a = lab.ingest("Use continuous AF with a wide zone for erratic flight.")
    lab.script.data["Facts"] = {"facts": [fact("Autofocus Techniques", "Use continuous AF with a wide zone for erratic flight.")]}
    b = lab.ingest("Again: use continuous AF with a wide zone for erratic flight.")
    notes = [o for o in lab.vault.all() if o.type == "photography_technique"]
    assert len(notes) == 1                                                          # one entity note, not one per source
    assert len(notes[0].facts) == 1 and {e.source_id for e in notes[0].facts[0].evidence} == {a, b}


def test_uncertain_mention_is_not_recorded_as_fact(lab):
    lab.script.data["Entities"] = {"entities": [ent("Kyoto", "place")]}
    lab.script.data["Facts"] = {"facts": [fact("Kyoto", "Marco might go to Kyoto next spring.", basis="uncertain")]}
    sid = lab.ingest("Marco mentioned he might go to Kyoto.")
    assert not [o for o in lab.vault.all() if o.title == "Kyoto"]
    assert json.loads(lab.conn.execute("SELECT stats_json FROM processing_runs WHERE source_id=?", (sid,)).fetchone()[0])["dropped_uncertain"] == 1


def test_fact_with_invalid_citation_is_dropped(lab):
    lab.script.data["Entities"] = {"entities": [ent("Panning")]}
    lab.script.data["Facts"] = {"facts": [fact("Panning", "Made-up claim.", seg="s9999")]}
    sid = lab.ingest("Some text.")
    assert not lab.vault.all()
    assert json.loads(next(r["detail_json"] for r in lab.conn.execute("SELECT * FROM source_stages WHERE source_id=?", (sid,)) if r["stage"] == "facts"))["dropped_invalid_citation"] == 1


def test_inferred_fact_goes_to_review_not_vault(lab):
    lab.script.data["Entities"] = {"entities": [ent("Panning")]}
    lab.script.data["Facts"] = {"facts": [fact("Panning", "Probably needs a monopod.", basis="inferred")]}
    lab.ingest("text")
    assert not lab.vault.all()                                                      # an INFERRED single-fact new entity: nothing auto-created
    assert review.list_items(lab.conn) == []                                        # ...and no review spam either (detail stays in the source chunks)
    lab.script.data["Entities"] = {"entities": [ent("Trip to Kyoto", "trip")]}
    lab.script.data["Facts"] = {"facts": [fact("Trip to Kyoto", "A trip to Kyoto was taken in spring.", basis="stated")]}
    lab.ingest("text 2", channel="note")                                            # consequential types from YOUR notes are queued for approval
    assert [i["kind"] for i in review.list_items(lab.conn)] == ["new_entity"]


def test_new_person_requires_approval_and_approval_writes(lab, settings):
    lab.script.data["Entities"] = {"entities": [ent("Alex Rivera", "person")]}
    lab.script.data["Facts"] = {"facts": [fact("Alex Rivera", "Alex is a wildlife photographer.")]}
    lab.ingest("Alex Rivera is a wildlife photographer.")
    assert not lab.vault.all()
    item = review.list_items(lab.conn)[0]
    assert item["kind"] == "new_entity" and item["payload"]["facts"][0]["evidence"]["source_id"]
    out = apply.decide(settings, lab.conn, item["id"], {"action": "approve"})
    assert out["status"] == "approved" and out["run_id"]
    assert lab.vault.get("person-alex-rivera").facts[0].statement == "Alex is a wildlife photographer."
    assert review.get_item(lab.conn, item["id"])["status"] == "approved"
    with pytest.raises(apply.DecisionError):
        apply.decide(settings, lab.conn, item["id"], {"action": "approve"})         # already decided


def test_rejected_proposal_is_not_proposed_again(lab, settings):
    lab.script.data["Entities"] = {"entities": [ent("Alex Rivera", "person")]}
    lab.script.data["Facts"] = {"facts": [fact("Alex Rivera", "Alex is a wildlife photographer.")]}
    lab.ingest("Alex Rivera is a wildlife photographer.")
    item = review.list_items(lab.conn)[0]
    apply.decide(settings, lab.conn, item["id"], {"action": "reject"})
    lab.ingest("Alex Rivera is a wildlife photographer.")      # same source text again -> duplicate capture, no reprocessing
    lab.script.data["Entities"] = {"entities": [ent("Alex Rivera", "person")]}
    assert review.list_items(lab.conn) == [] and not lab.vault.all()


def test_ambiguous_person_is_never_auto_merged(lab, settings):
    with lab.vault.transaction("t", "seed person") as tx:
        tx.create("person", "Alex Rivera", tags=[])
    lab.script.data["Entities"] = {"entities": [ent("Alex", "person")]}
    lab.script.data["Facts"] = {"facts": [fact("Alex", "Alex loves herons.")]}
    lab.ingest("Alex loves herons.")
    assert lab.vault.get("person-alex-rivera").facts == []                            # nothing merged
    item = review.list_items(lab.conn)[0]
    assert item["kind"] == "entity_resolution" and item["payload"]["candidates"][0]["id"] == "person-alex-rivera"
    with pytest.raises(apply.DecisionError):
        apply.decide(settings, lab.conn, item["id"], {"action": "merge", "merge_into": "person-someone-else"})
    apply.decide(settings, lab.conn, item["id"], {"action": "merge", "merge_into": "person-alex-rivera"})
    assert lab.vault.get("person-alex-rivera").facts[0].statement == "Alex loves herons."


def test_conflict_goes_to_review_and_old_fact_is_untouched(lab, settings):
    with lab.vault.transaction("t", "seed") as tx:
        o = tx.create("place", "Marsh Boardwalk", tags=[])
        temporal.add_fact(o, "Opens at 6am.", confidence=C.OBSERVED, evidence=[Evidence(source_id="src-x")], effective_from=None)
    lab.script.data["Entities"] = {"entities": [ent("Marsh Boardwalk", "place")]}
    lab.script.data["Facts"] = {"facts": [fact("Marsh Boardwalk", "Opens at 8am.")]}
    lab.script.judgements = [{"relation": "conflict", "reason": "different opening time"}]
    lab.ingest("The boardwalk opens at 8am.")
    note = lab.vault.get("place-marsh-boardwalk")
    assert [f.statement for f in note.facts] == ["Opens at 6am."]
    item = review.list_items(lab.conn)[0]
    assert item["kind"] == "conflict" and "8am" in item["payload"]["new"]["statement"]
    # resolve: user decides the new information replaces the old, from a date
    out = apply.decide(settings, lab.conn, item["id"], {"action": "replace", "effective_from": "2026-09-01"})
    note = lab.vault.get("place-marsh-boardwalk")
    assert [f.state.value for f in note.facts] == ["SUPERSEDED", "CURRENT"] and note.facts[1].statement == "Opens at 8am."
    assert note.facts[0].effective_to.isoformat() == "2026-09-01"


def test_preference_change_always_needs_approval_and_preserves_history(lab, settings):
    with lab.vault.transaction("t", "seed") as tx:
        o = tx.create("preference", "Coffee roast", domain="food", tags=[])
        temporal.add_fact(o, "Prefers dark roast coffee.", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
    lab.script.data["Entities"] = {"entities": [ent("Coffee roast", "preference")]}
    lab.script.data["Facts"] = {"facts": [fact("Coffee roast", "Now prefers light roast coffee.", date="2026-06-01")]}
    lab.script.judgements = [{"relation": "supersede", "reason": "taste changed"}]
    lab.ingest("I now prefer light roast coffee.", channel="note")
    assert [f.statement for f in lab.vault.get("pref-coffee-roast").facts] == ["Prefers dark roast coffee."]
    item = review.list_items(lab.conn)[0]
    assert item["kind"] == "preference_change"
    apply.decide(settings, lab.conn, item["id"], {"action": "approve"})
    pref = lab.vault.get("pref-coffee-roast")
    cur = temporal.current_facts(pref)
    assert [f.statement for f in cur] == ["Now prefers light roast coffee."] and len(pref.facts) == 2
    assert validate_vault(lab.vault) == []


def test_dated_ai_update_of_ai_fact_supersedes_automatically(lab):
    with lab.vault.transaction("t", "seed") as tx:
        o = tx.create("place", "Harbor Cafe", tags=[])
        temporal.add_fact(o, "Closes at 5pm.", confidence=C.OBSERVED, evidence=[Evidence(source_id="src-x")])
    lab.script.data["Entities"] = {"entities": [ent("Harbor Cafe", "place")]}
    lab.script.data["Facts"] = {"facts": [fact("Harbor Cafe", "Closes at 7pm.", date="2026-09-01")]}
    lab.script.judgements = [{"relation": "supersede", "reason": "new hours"}]
    lab.ingest("Harbor Cafe now closes at 7pm (from September 2026).")
    f = lab.vault.get("place-harbor-cafe").facts
    assert [x.state.value for x in f] == ["SUPERSEDED", "CURRENT"] and review.list_items(lab.conn) == []


def test_relationships_created_between_resolved_entities(lab):
    lab.script.data["Entities"] = {"entities": [ent("Birds in Flight"), ent("Panning")]}
    lab.script.data["Facts"] = {"facts": [fact("Birds in Flight", "Photographing flying birds."), fact("Panning", "Pan at constant speed.")]}
    lab.script.data["Relationships"] = {"relationships": [{"subject": "Birds in Flight", "predicate": "uses", "object": "Panning",
                                                          "segment_id": "s0001", "basis": "stated"}]}
    lab.ingest("Birds in flight photographers use panning.")
    bif = lab.vault.get("phototech-birds-in-flight")
    assert [(r.type, r.target) for r in bif.relationships] == [("uses", "phototech-panning")]
    assert validate_vault(lab.vault) == []


def test_user_authored_note_yields_explicit_confidence(lab):
    lab.script.data["Entities"] = {"entities": [ent("Lens cleaning", "topic")]}
    lab.script.data["Facts"] = {"facts": [fact("Lens cleaning", "Clean the lens with a microfibre cloth.")]}
    lab.ingest("Clean the lens with a microfibre cloth.", channel="vault-inbox")
    f = lab.vault.get("topic-lens-cleaning").facts[0]
    assert f.confidence == C.EXPLICIT and f.origin == Origin.USER_STATED


def test_provider_outage_defers_processing_and_surfaces_failure(lab):
    lab.fake.up = False
    sid = lab.ingest("Some text worth keeping.")
    assert lab.repo.get(sid)["processing_state"] == "failed" and "classify" in lab.repo.get(sid)["last_error"]
    assert [i["kind"] for i in review.list_items(lab.conn)] == ["ingest_failed"]
    assert lab.repo.original_path(sid).exists()                                      # source preserved regardless
    lab.fake.up = True
    from jangobrain.ingest import pipeline
    pipeline.requeue(lab.conn, sid)
    w = Worker(lab.settings)
    while w.process_one(lab.conn):
        pass
    assert lab.repo.get(sid)["processing_state"] == "processed" and review.list_items(lab.conn) == []


def test_write_stage_failure_rolls_back_vault(lab, monkeypatch):
    lab.script.data["Entities"] = {"entities": [ent("Panning"), ent("Exposure Techniques")]}
    lab.script.data["Facts"] = {"facts": [fact("Panning", "Pan at constant speed."), fact("Exposure Techniques", "Use 1/2000s.")]}
    from jangobrain.processor import executor
    real = executor.Executor.apply
    calls = {"n": 0}

    def boom(self, action):
        calls["n"] += 1
        if action["entity"]["name"] == "Exposure Techniques":
            raise RuntimeError("disk full")
        return real(self, action)

    monkeypatch.setattr(executor.Executor, "apply", boom)
    lab.settings.worker.max_attempts = 1
    sid = lab.ingest("text")
    assert lab.repo.get(sid)["processing_state"] == "failed"
    assert not [o for o in lab.vault.all()]                                          # first action's write was rolled back
    assert validate_vault(lab.vault) == []


def test_informational_review_items_can_be_dismissed_and_capture_retried(lab, settings):
    from jangobrain.db import queue
    a = review.create_item(lab.conn, "ingest_failed", "Broken file", "x")
    b = review.create_item(lab.conn, "capture_failed", "https://example.com/x", "x", payload={"url": "https://example.com/x", "user_context": "why"})
    assert apply.decide(settings, lab.conn, a, {"action": "dismiss"})["status"] == "resolved"
    apply.decide(settings, lab.conn, b, {"action": "retry"})
    assert lab.conn.execute("SELECT payload_json FROM jobs WHERE type='web.capture'").fetchone()
    with pytest.raises(apply.DecisionError):
        apply.decide(settings, lab.conn, review.create_item(lab.conn, "conflict", "c", "s"), {"action": "dismiss"})


# ---------- deterministic hedge guard (mere mentions are not facts) ----------
@pytest.mark.parametrize("basis,statement,segment,expected", [
    ("stated", "Marco will go to Kyoto next spring.", "Marco mentioned he might go to Kyoto next spring if flights are cheap.", "uncertain"),
    ("stated", "The 600mm lens should be rented.", "I should rent the 600mm lens for the weekend.", "uncertain"),
    ("stated", "Alex plans to rent the 600mm lens.", "Alex rents the 600mm lens every November.", "stated"),
    ("uncertain", "Use continuous AF for erratic flight.", "Use continuous AF with a wide zone because flight paths are erratic.", "stated"),
    ("inferred", "The boardwalk is popular.", "Many photographers visit the boardwalk each week.", "inferred"),
    ("stated", "The trip is booked.", "We are considering booking the trip. The hotel looks nice.", "uncertain"),
    ("stated", "Nothing has been booked yet.", "We have not booked anything yet. The boardwalk opens at 6am.", "stated"),
])
def test_calibrate_basis(basis, statement, segment, expected):
    from jangobrain.processor.gate import calibrate_basis
    assert calibrate_basis(basis, statement, segment) == expected


def test_model_mislabelling_advice_as_uncertain_does_not_lose_the_fact(lab):
    lab.script.data["Entities"] = {"entities": [ent("Autofocus Techniques")]}
    lab.script.data["Facts"] = {"facts": [fact("Autofocus Techniques", "Use continuous AF with a wide zone for erratic flight.", basis="uncertain")]}
    lab.ingest("Use continuous AF with a wide zone because flight paths are erratic.")
    assert lab.vault.get("phototech-autofocus-techniques").facts[0].statement.startswith("Use continuous AF")


def test_hedged_source_sentence_overrides_a_confident_model_label(lab):
    lab.script.data["Entities"] = {"entities": [ent("Kyoto", "place")]}
    lab.script.data["Facts"] = {"facts": [fact("Kyoto", "Marco will visit Kyoto next spring.", basis="stated")]}
    sid = lab.ingest("Marco mentioned he might go to Kyoto next spring if flights are cheap.")
    assert not lab.vault.all() and json.loads(lab.conn.execute("SELECT stats_json FROM processing_runs WHERE source_id=?", (sid,)).fetchone()[0])["dropped_uncertain"] == 1


def test_document_title_is_not_an_entity_and_user_context_is_a_separate_window(lab):
    lab.script.data["Entities"] = {"entities": [ent("Article 1", "topic")]}
    lab.script.data["Facts"] = {"facts": [fact("Article 1", "Something.")]}
    lab.ingest("Body text.", context="because it is useful")
    assert not lab.vault.all()
    ents_calls = [c for c in lab.fake.calls if (c["schema"] or {}).get("title") == "Entities"]
    assert len(ents_calls) == 2 and "why this was saved" in ents_calls[1]["messages"][-1]["content"] and "why this was saved" not in ents_calls[0]["messages"][-1]["content"]


def test_plural_and_containment_resolution_avoid_fragmentation():
    from jangobrain.knowledge.models import KnowledgeObject
    from jangobrain.processor.resolve import EntityIndex, norm
    assert norm("Herons") == norm("heron") and norm("Lenses") == norm("lens") and norm("The Autofocus Techniques") == "autofocus technique"
    idx = EntityIndex({"topic-heron": KnowledgeObject(id="topic-heron", type="topic", title="Heron"),
                       "phototech-af": KnowledgeObject(id="phototech-af", type="photography_technique", title="Autofocus Techniques")})
    assert idx.resolve("herons", "topic").object_id == "topic-heron"
    r = idx.resolve("Autofocus", "topic")
    assert r.kind == "ambiguous" and r.candidates[0]["id"] == "phototech-af"           # asks instead of creating a near-duplicate note
    assert idx.resolve("Exposure", "topic").kind == "new"


def test_thin_entities_do_not_become_notes_but_substantial_ones_do(lab):
    lab.script.data["Entities"] = {"entities": [ent("ISO", "photography_technique"), ent("Exposure Techniques")]}
    lab.script.data["Facts"] = {"facts": [fact("ISO", "Raise ISO in overcast light."),
                                          fact("Exposure Techniques", "Use 1/2000s for small birds."), fact("Exposure Techniques", "Use 1/1250s for herons.")]}
    lab.settings.processing.min_facts_new_entity = 2
    sid = lab.ingest("Raise ISO in overcast light. Use 1/2000s for small birds. Use 1/1250s for herons.")
    assert [o.title for o in lab.vault.all() if o.type == "photography_technique"] == ["Exposure Techniques"]
    assert json.loads(lab.conn.execute("SELECT stats_json FROM processing_runs WHERE source_id=?", (sid,)).fetchone()[0])["thin_entities_skipped"] == 1


def test_same_fact_on_several_entities_is_written_once(lab):
    lab.script.data["Entities"] = {"entities": [ent("Panning"), ent("Gimbal head", "equipment"), ent("Ballhead", "equipment")]}
    s = "A gimbal head will be used instead of a ballhead for panning."
    lab.script.data["Facts"] = {"facts": [fact("Panning", s + " (a)"), fact("Gimbal head", s), fact("Ballhead", s)]}
    lab.script.data["Facts"]["facts"][0]["statement"] = s
    lab.ingest("Gimbal heads suit panning better.")
    total = sum(len(o.facts) for o in lab.vault.all() if o.type != "source")
    assert total <= 1


def test_booking_confirmations_become_one_trip_proposal_and_later_emails_join_it(lab, settings):
    lab.script.data["Classification"] = {"doc_kind": "hotel booking confirmation", "primary_domain": "travel", "secondary_domains": [], "confidence": 1.0}
    lab.script.data["Entities"] = {"entities": [ent("Hotel Aurora", "place"), ent("Alex", "person")]}
    lab.script.data["Facts"] = {"facts": []}
    lab.script.data["TripExtraction"] = {"is_booking": True, "destination": "Lisbon", "start_date": "2027-03-12", "end_date": "2027-03-15",
        "segments": [{"kind": "hotel", "summary": "Hotel Aurora Lisbon is booked 12-15 March 2027 (confirmation HA-88231).", "segment_id": "s0001"}]}
    lab.ingest("Hotel Aurora confirms your reservation. Check-in 12 March 2027, check-out 15 March 2027. Confirmation HA-88231.")
    assert not lab.vault.all()                                                      # nothing consequential is written yet
    items = review.list_items(lab.conn)
    assert [i["title"] for i in items] == ["New trip: Lisbon trip Mar 2027"]        # one trip proposal; no junk person for the addressee
    item = items[0]
    assert item["payload"]["entity"]["attrs"]["trip_status"] == "booked" and item["payload"]["facts"][0]["evidence"]["locator"]
    apply.decide(settings, lab.conn, item["id"], {"action": "approve"})
    trip = lab.vault.get("trip-lisbon-trip-mar-2027")
    assert trip.attrs["trip_status"] == "booked" and str(trip.attrs["start_date"]) == "2027-03-12" and str(trip.attrs["end_date"]) == "2027-03-15"
    # a flight email for the same trip now lands on that trip automatically (it exists, the facts are stated and cited)
    lab.script.data["Classification"]["doc_kind"] = "flight booking confirmation"
    lab.script.data["TripExtraction"] = {"is_booking": True, "destination": "Lisbon", "start_date": "2027-03-11", "end_date": "2027-03-15",
        "segments": [{"kind": "flight", "summary": "SkyJet 117 departs Washington (IAD) 11 March 2027 6:25 PM, arrives Lisbon 12 March (ref SJ4K7Q).", "segment_id": "s0001"}]}
    lab.ingest("Your SkyJet flight is booked. Booking reference SJ4K7Q. SkyJet 117 departs IAD 11 March 2027.")
    trip = lab.vault.get("trip-lisbon-trip-mar-2027")
    assert [f.statement[:10] for f in trip.facts] == ["Hotel Auro", "SkyJet 117"] and review.list_items(lab.conn) == []


def test_non_booking_with_booking_words_creates_no_trip(lab):
    lab.script.data["Classification"] = {"doc_kind": "marketing email about hotel deals", "primary_domain": "travel", "secondary_domains": [], "confidence": 1.0}
    lab.script.data["TripExtraction"] = {"is_booking": False, "destination": "", "segments": []}
    lab.ingest("Book now! Hotel deals in Lisbon this spring.")
    assert not lab.vault.all() and review.list_items(lab.conn) == []


def test_approving_two_proposals_for_the_same_new_trip_creates_one_trip(lab, settings):
    lab.script.data["Classification"] = {"doc_kind": "booking confirmation", "primary_domain": "travel", "secondary_domains": [], "confidence": 1.0}
    lab.script.data["Entities"] = {"entities": []}
    for kind, summary in (("hotel", "Hotel Aurora is booked 12-15 March 2027."), ("flight", "SkyJet 117 departs 11 March 2027.")):
        lab.script.data["TripExtraction"] = {"is_booking": True, "destination": "Lisbon", "start_date": "2027-03-12", "end_date": "2027-03-15",
                                             "segments": [{"kind": kind, "summary": summary, "segment_id": "s0001"}]}
        lab.ingest(f"{kind} booking confirmation text")
    items = review.list_items(lab.conn)
    assert len(items) == 2
    for it in items:
        apply.decide(settings, lab.conn, it["id"], {"action": "approve"})
    trips = [o for o in lab.vault.all() if o.type == "trip"]
    assert len(trips) == 1 and len(trips[0].facts) == 2


def test_you_are_never_proposed_as_a_person_and_your_identifiers_are_not_recorded(lab):
    lab.settings.processing.my_names = ["Alexander Example", "Alex"]
    lab.script.data["Entities"] = {"entities": [ent("Alexander Example", "person"), ent("Alex", "person")]}
    lab.script.data["Facts"] = {"facts": [fact("Alexander Example", "Alexander Example has E-ticket 000-0000000001."), fact("Alex", "Alex is a traveler.")]}
    lab.ingest("Booking for Alexander Example. E-ticket 000-0000000001.")
    assert not lab.vault.all() and review.list_items(lab.conn) == []


def test_receipts_and_quotes_from_other_people_do_not_create_projects_events_or_junk_entities(lab):
    lab.script.data["Entities"] = {"entities": [ent("Order 1000000001", "project"), ent("Tuesday, July 08", "event"), ent("owner@example.com", "person"),
                                                ent("Estimate 3105", "project"), ent("Kenya Safari", "trip"), ent("United Electric Company", "organization")]}
    lab.script.data["Facts"] = {"facts": [fact("Order 1000000001", "Order shipped."), fact("Tuesday, July 08", "Delivery on that day."),
                                          fact("owner@example.com", "Is the account email."), fact("Estimate 3105", "Estimate total is $4,000."),
                                          fact("Kenya Safari", "Safari planned."), fact("United Electric Company", "Provided estimate 3105."),
                                          fact("United Electric Company", "Located in Centreville.")]}
    lab.ingest("Receipt and estimate text from a vendor.")
    assert [o.title for o in lab.vault.all() if o.type != "source"] == ["United Electric Company"]          # only a real organization with substance
    assert review.list_items(lab.conn) == []


def test_junk_entity_names():
    from jangobrain.processor.gate import junk_entity_name as j
    for n in ("owner@example.com", "Tuesday, July 08", "7/2/2025", "2025-07-02", "Order 1000000001", "Estimate 3105", "#12345"):
        assert j(n), n
    for n in ("Costco", "Hotel Aurora", "July Fourth Parade", "Estimate Corp"):
        assert not j(n), n


def test_truncated_model_json_is_salvaged_and_generic_words_are_not_entities():
    from jangobrain.ai.tasks import _loads
    from jangobrain.processor.gate import junk_entity_name
    broken = '{"entities": [{"name": "A", "type": "person"}, {"name": "B", "type": "place"}, {"name": "C", "ty'
    assert [e["name"] for e in _loads(broken)["entities"]] == ["A", "B"]
    assert junk_entity_name("airlines") and junk_entity_name("Hotel") and not junk_entity_name("United Airlines")


def test_resolver_answers_obvious_questions_itself():
    from jangobrain.knowledge.models import KnowledgeObject
    from jangobrain.processor.resolve import EntityIndex

    def obj(i, t, title, aliases=()):
        return KnowledgeObject(id=i, type=t, title=title, aliases=list(aliases))
    idx = EntityIndex({o.id: o for o in [obj("p-t", "person", "Robin Lee Example"), obj("p-j", "person", "Alexander Jordan Example"),
                                           obj("o-u", "organization", "United Airlines", ["United"]), obj("pl-w", "place", "Washington")]})
    assert idx.resolve("EXAMPLE/ROBIN", "person").object_id == "p-t"            # airline-style name
    assert idx.resolve("Robin Example", "person").object_id == "p-t"            # same first and last name, middle name omitted
    assert idx.resolve("Example", "person").kind == "skip"                      # a bare surname is not worth a question
    assert idx.resolve("United Airlines, Inc.", "organization").object_id == "o-u"
    assert idx.resolve("united.com", "organization").object_id == "o-u"
    assert idx.resolve("Washington, DC, US (IAD)", "place").object_id == "pl-w"
    idx.add(obj("t-cam", "topic", "Camera"))
    assert idx.resolve("KEH Camera", "organization").kind == "new"              # a company is not the generic topic in its name
    assert idx.resolve("Maria Example", "person").kind == "new"                 # a different person is still new
