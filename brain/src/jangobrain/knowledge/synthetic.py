"""Synthetic (fictional) knowledge used to exercise the knowledge layer. Contains no personal data."""
from __future__ import annotations

from datetime import date, datetime, UTC

from .models import Confidence as C, Evidence, Origin
from .temporal import add_fact, add_relationship, supersede_fact
from .vault import Vault

VERSION = "synthetic-1"
TAGS = ["synthetic"]


def _ev(src: str, title: str, typ: str, locator: str | None = None, conf: float = 0.9, loc: str | None = None) -> Evidence:
    return Evidence(source_id=src, source_type=typ, source_title=title, location=loc, locator=locator,
                    captured_at=date(2026, 9, 1), extracted_at=datetime(2026, 9, 2, 12, 0, tzinfo=UTC),
                    confidence=conf, processing_version=VERSION)


def seed(vault: Vault) -> dict[str, str]:
    runs: dict[str, str] = {}
    with vault.transaction("synthetic-seed", "Seed synthetic test knowledge") as tx:
        runs["seed"] = tx.run_id
        s1 = tx.create("source", "Mastering Birds in Flight (web article)", id="src-synth-0001", tags=TAGS,
                       source_type="web", content_sha256="0" * 64, original_location="https://example.invalid/bif-article",
                       captured_at=date(2026, 9, 1))
        s2 = tx.create("source", "Wildlife AF Handbook (PDF)", id="src-synth-0002", tags=TAGS, source_type="document",
                       content_sha256="1" * 64, captured_at=date(2026, 9, 1), repo_path="documents/af-handbook.pdf")
        s3 = tx.create("source", "Panning Masterclass (video)", id="src-synth-0003", tags=TAGS, source_type="video",
                       content_sha256="2" * 64, original_location="https://example.invalid/panning-video",
                       captured_at=date(2026, 9, 3), user_context="Saved because the pan speed advice matches my 600mm lens.")
        e1 = _ev(s1.id, s1.title, "web", "section 2", loc="https://example.invalid/bif-article")
        e2 = _ev(s2.id, s2.title, "document", "p. 14", 0.85)
        e3 = _ev(s3.id, s3.title, "video", "04:10", 0.7)

        bif = tx.create("photography_technique", "Birds in Flight", tags=TAGS, area="field_craft",
                        summary="Photographing flying birds sharply.")
        af = tx.create("photography_technique", "Autofocus Techniques", tags=TAGS, area="autofocus")
        exp = tx.create("photography_technique", "Exposure Techniques", tags=TAGS, area="exposure")
        pan = tx.create("photography_technique", "Panning", tags=TAGS, area="panning")
        # three sources contribute to four consolidated entities (no note-per-fact, no note-per-source-summary)
        add_fact(af, "Use continuous AF with a wide zone for erratic flight paths.", confidence=C.INFERRED, evidence=[e1, e2])
        add_fact(af, "Back-button focus keeps tracking separate from the shutter.", confidence=C.INFERRED, evidence=[e2])
        add_fact(exp, "Shutter speed of 1/2000s or faster freezes small birds' wings.", confidence=C.INFERRED, evidence=[e1])
        add_fact(pan, "Pan with the bird and release at constant speed; 1/250s gives wing blur.", confidence=C.OBSERVED, evidence=[e3])
        add_fact(bif, "Overcast light favours higher ISO over slower shutter speeds.", confidence=C.UNCERTAIN, evidence=[e1])
        for t in (af, exp, pan):
            add_relationship(bif, "uses", t.id, evidence=[e1], confidence=C.INFERRED)
            add_relationship(t, "part_of", bif.id, confidence=C.INFERRED, evidence=[e1])

        marsh = tx.create("place", "Lakeside Marsh", tags=TAGS, kind="park", precision="neighbourhood")
        spot = tx.create("photography_location", "Lakeside Marsh Boardwalk", tags=TAGS, place=marsh.id, subjects=["herons", "egrets"])
        add_relationship(spot, "located_in", marsh.id)
        add_relationship(spot, "photographed_at", bif.id, confidence=C.OBSERVED, evidence=[e1])
        alex = tx.create("person", "Alex Rivera", tags=TAGS, relationship_to_user="friend (fictional)")
        trip = tx.create("trip", "Marsh Weekend", tags=TAGS, trip_status="planned", start_date=date(2030, 11, 7),
                         end_date=date(2030, 11, 8), destinations=[marsh.id], companions=[alex.id])
        add_relationship(trip, "visited", spot.id, confidence=C.UNCERTAIN, evidence=[e1],
                         note="Planned only; not proof the trip happened.")
        diner = tx.create("restaurant", "Test Diner", tags=TAGS, cuisine="american", place=marsh.id, **{"would_return": "maybe"})
        add_relationship(diner, "companion_of", alex.id, confidence=C.EXPLICIT)

        proj = tx.create("project", "Personal Second Brain", tags=TAGS, project_status="active",
                         goal="A private local-first knowledge system.", next_actions=["Finish Phase 2 validation"])
        dec = tx.create("decision", "Vector store choice", tags=TAGS, decision_status="decided", decided_on=date(2026, 10, 1),
                        decision="Use LanceDB for vectors (rebuildable index only).", project=proj.id,
                        rationale="Embedded, no server, rebuildable from Markdown.")
        add_fact(dec, "LanceDB chosen as the vector index.", confidence=C.EXPLICIT, origin=Origin.USER_STATED,
                 effective_from=date(2026, 10, 1))
        proj.key_decisions = [dec.id]
        add_relationship(dec, "decided_in", proj.id)

        coffee = tx.create("preference", "Coffee roast", tags=TAGS, domain="food", polarity="likes", basis="explicit")
        add_fact(coffee, "Prefers dark roast coffee.", confidence=C.EXPLICIT, origin=Origin.USER_STATED,
                 effective_from=date(2024, 1, 1))
        runs["coffee_fact"] = coffee.facts[0].id

    # a later, separate processing run: a preference changes and a decision is revisited
    with vault.transaction("synthetic-update", "Preference change (coffee roast superseded)") as tx:
        runs["update"] = tx.run_id
        coffee = tx.get("pref-coffee-roast")
        supersede_fact(coffee, runs["coffee_fact"], "Prefers light roast coffee.", effective_from=date(2026, 6, 1),
                       confidence=C.EXPLICIT, origin=Origin.USER_STATED, run_id=tx.run_id,
                       reason="User said their taste changed.")
        tx.touch(coffee)
    return runs
