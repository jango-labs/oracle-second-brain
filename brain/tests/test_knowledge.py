import shutil
from datetime import date

import pytest
import yaml

from jangobrain.knowledge import markdown, temporal
from jangobrain.knowledge.models import Confidence as C, Evidence, KnowledgeObject, Origin, SourceRecord, TemporalState
from jangobrain.knowledge.schema import BUILTIN_DIR, SchemaRegistry, TypeSchema
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.validate import validate_object, validate_vault
from jangobrain.knowledge.vault import FOLDERS, Vault, VaultConflict, render_template

EV = Evidence(source_id="src-1", source_title="S", locator="p. 1")


@pytest.fixture
def vault(tmp_path):
    return Vault.init(tmp_path / "v")


@pytest.fixture
def seeded(vault):
    return vault, seed(vault)


def errors(v):
    return [i for i in validate_vault(v) if i.level == "error"]


# ---------- structure & schemas ----------
def test_vault_structure_matches_spec(vault):
    for f in FOLDERS:
        assert (vault.root / f).is_dir(), f
    assert (vault.root / ".git").is_dir()


def test_all_required_object_types_exist(vault):
    need = {"person", "place", "trip", "project", "event", "decision", "preference", "idea", "product", "purchase",
            "restaurant", "recipe", "photography_location", "photography_technique", "equipment", "article", "book",
            "video", "document", "home_asset", "journal_entry", "source"}
    assert need <= set(vault.registry.types())


def test_every_type_has_valid_template(vault):
    for s in vault.registry.schemas.values():
        text = (vault.root / "_System" / "Templates" / f"{s.label}.md").read_text()
        data, _ = markdown.parse(text)
        assert data["type"] == s.type and set(s.fields) <= set(data)


def test_new_type_needs_no_code_change(vault):
    (vault.root / "_System" / "Schemas" / "wine.yaml").write_text(
        "type: wine\nlabel: Wine\nfolder: 07_Food\nid_prefix: wine\nfields:\n  vintage: number\n  grape: string\n")
    v = Vault(vault.root)
    with v.transaction("t", "new type") as tx:
        tx.create("wine", "Test Pinot", vintage=2020, grape="pinot noir")
    assert validate_vault(v) == []


def test_schema_rejects_base_key_collision_and_dup_prefix(tmp_path):
    d = tmp_path / "s"
    shutil.copytree(BUILTIN_DIR, d)
    (d / "bad.yaml").write_text("type: bad\nlabel: Bad\nfolder: x\nid_prefix: bad\nfields:\n  title: string\n")
    with pytest.raises(ValueError, match="collide"):
        SchemaRegistry.from_dir(d)
    (d / "bad.yaml").write_text("type: bad\nlabel: Bad\nfolder: x\nid_prefix: person\n")
    with pytest.raises(ValueError, match="id_prefix"):
        SchemaRegistry.from_dir(d)


def test_enum_yaml_boolean_trap_is_reported():
    with pytest.raises(ValueError, match="quote yes/no"):
        TypeSchema.model_validate(yaml.safe_load(
            "type: t\nlabel: T\nfolder: f\nid_prefix: t\nfields:\n  x: {type: enum, values: [yes, no]}\n"))


def test_init_refuses_non_empty_directory(tmp_path):
    (tmp_path / "personal").mkdir()
    (tmp_path / "personal" / "note.md").write_text("mine")
    with pytest.raises(FileExistsError):
        Vault.init(tmp_path / "personal")
    assert (tmp_path / "personal" / "note.md").read_text() == "mine"


# ---------- roundtrip, provenance, confidence ----------
def test_markdown_roundtrip_preserves_body_and_data(vault):
    with vault.transaction("t", "rt") as tx:
        o = tx.create("topic", "Roundtrip", body="# Roundtrip\n\nMy own words.", area="x", tags=["a"])
        temporal.add_fact(o, "A fact.", confidence=C.INFERRED, evidence=[EV], effective_from=date(2026, 1, 2))
    again = vault.get("topic-roundtrip")
    assert again.body.strip() == "# Roundtrip\n\nMy own words."
    assert again.facts[0].evidence[0].locator == "p. 1" and again.facts[0].effective_from == date(2026, 1, 2)
    assert again.attrs["area"] == "x"
    assert "&id" not in (vault.root / "13_Reference" / "Roundtrip.md").read_text()


def test_user_text_outside_generated_block_survives_rewrite(vault):
    with vault.transaction("t", "c") as tx:
        tx.create("topic", "Keep", body="# Keep\n\nhand written")
    p = vault.root / "13_Reference" / "Keep.md"
    p.write_text(p.read_text().replace("hand written", "hand written, edited in Obsidian"))
    with vault.transaction("t", "u") as tx:
        o = tx.get("topic-keep")
        temporal.add_fact(o, "x", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
        tx.touch(o)
    assert "edited in Obsidian" in p.read_text()


def test_ai_fact_without_evidence_is_refused():
    o = KnowledgeObject(id="topic-x", type="topic", title="X")
    with pytest.raises(ValueError, match="Evidence"):
        temporal.add_fact(o, "unsupported", confidence=C.INFERRED)
    temporal.add_fact(o, "I said so", confidence=C.EXPLICIT, origin=Origin.USER_STATED)


def test_inferred_is_distinct_from_explicit():
    assert C.INFERRED != C.EXPLICIT
    assert {c.value for c in C} == {"CONFIRMED", "EXPLICIT", "INFERRED", "OBSERVED", "UNCERTAIN", "CONFLICTING", "SUPERSEDED"}


def test_duplicate_fact_merges_evidence_instead_of_duplicating():
    o = KnowledgeObject(id="topic-x", type="topic", title="X")
    temporal.add_fact(o, "Same.", confidence=C.INFERRED, evidence=[EV])
    temporal.add_fact(o, "same.", confidence=C.INFERRED, evidence=[Evidence(source_id="src-2")])
    assert len(o.facts) == 1 and len(o.facts[0].evidence) == 2


def test_source_record_schema_keeps_user_context_separate():
    r = SourceRecord(source_id="src-1", source_type="web", title="T", content_sha256="a" * 64,
                     captured_at="2026-09-01T00:00:00Z", user_context="why it matters")
    assert r.user_context == "why it matters" and "user_context" not in r.title
    assert SourceRecord.model_validate_json(r.model_dump_json()) == r


# ---------- temporal ----------
def test_supersede_keeps_history_and_answers_both_questions(seeded):
    v, runs = seeded
    pref = v.get("pref-coffee-roast")
    cur = temporal.current_facts(pref)
    assert [f.statement for f in cur] == ["Prefers light roast coffee."]
    assert [f.statement for f in temporal.facts_as_of(pref, date(2025, 5, 1))] == ["Prefers dark roast coffee."]
    assert [f.statement for f in temporal.facts_as_of(pref, date(2026, 6, 1))] == ["Prefers light roast coffee."]
    chain = temporal.history(pref, cur[0].id)
    assert [f.state for f in chain] == [TemporalState.SUPERSEDED, TemporalState.CURRENT]


def test_only_current_facts_can_be_superseded_or_backdated():
    o = KnowledgeObject(id="pref-x", type="preference", title="X")
    f = temporal.add_fact(o, "a", confidence=C.EXPLICIT, origin=Origin.USER_STATED, effective_from=date(2026, 5, 1))
    with pytest.raises(ValueError, match="before"):
        temporal.supersede_fact(o, f.id, "b", effective_from=date(2026, 1, 1), confidence=C.EXPLICIT, origin=Origin.USER_STATED)
    temporal.supersede_fact(o, f.id, "b", effective_from=date(2026, 6, 1), confidence=C.EXPLICIT, origin=Origin.USER_STATED)
    with pytest.raises(ValueError, match="CURRENT"):
        temporal.supersede_fact(o, f.id, "c", effective_from=date(2026, 7, 1), confidence=C.EXPLICIT, origin=Origin.USER_STATED)


def test_end_fact_marks_previous():
    o = KnowledgeObject(id="topic-x", type="topic", title="X")
    f = temporal.add_fact(o, "lives in A", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
    temporal.end_fact(o, f.id, date(2026, 1, 1))
    assert f.state == TemporalState.PREVIOUS and not temporal.current_facts(o)


# ---------- synthetic corpus: consolidation, provenance, relationships ----------
def test_synthetic_vault_validates_clean(seeded):
    v, _ = seeded
    assert validate_vault(v) == []


def test_knowledge_is_entity_centric_with_multi_source_provenance(seeded):
    v, _ = seeded
    types = [o.type for o in v.all()]
    assert types.count("photography_technique") == 4 and types.count("source") == 3
    af = v.get("phototech-autofocus-techniques")
    assert {e.source_id for f in af.facts for e in f.evidence} == {"src-synth-0001", "src-synth-0002"}
    assert all(f.evidence for f in af.facts)
    assert af.facts[0].evidence[0].processing_version == "synthetic-1"


def test_relationships_and_backlinks(seeded):
    v, _ = seeded
    bif = v.get("phototech-birds-in-flight")
    assert {r.target for r in bif.relationships} >= {"phototech-panning", "phototech-autofocus-techniques"}
    assert ("phototech-birds-in-flight", "uses") in v.backlinks("phototech-panning")
    text = (v.root / "04_Photography" / "Birds in Flight.md").read_text()
    assert "[[Panning]]" in text  # wikilinks resolved by title for Obsidian


def test_planned_trip_is_not_treated_as_occurred(seeded):
    v, _ = seeded
    trip = v.get("trip-marsh-weekend")
    r = [r for r in trip.relationships if r.type == "visited"][0]
    assert trip.attrs["trip_status"] == "planned" and r.confidence == C.UNCERTAIN


def test_find_by_title_and_alias(seeded):
    v, _ = seeded
    assert [o.id for o in v.find("birds in flight")] == ["phototech-birds-in-flight"]


# ---------- validation catches problems ----------
def test_validation_detects_problems(vault):
    with vault.transaction("t", "bad data") as tx:
        tx.create("trip", "Bad Trip", trip_status="teleporting")
        tx.create("decision", "No status")
        o = tx.create("topic", "Dangling", related=["topic-ghost"])
        o.facts.append(__import__("jangobrain.knowledge.models", fromlist=["Fact"]).Fact(statement="no proof", confidence=C.INFERRED))
        tx.touch(o)
        temporal.add_relationship(o, "uses", "topic-ghost")
    codes = {i.code for i in validate_vault(vault)}
    assert {"bad_value", "missing_required", "no_provenance", "dangling_relationship", "dangling_reference"} <= codes


def test_validation_flags_unknown_type_duplicates_and_parse_errors(vault):
    (vault.root / "00_Inbox" / "broken.md").write_text("---\nid: x\n: : bad\n---\n")
    (vault.root / "00_Inbox" / "mine.md").write_text("just a personal note, no frontmatter")
    with vault.transaction("t", "dup") as tx:
        tx.create("topic", "One", id="topic-same")
    p = vault.root / "13_Reference" / "One.md"
    (vault.root / "13_Reference" / "Copy.md").write_text(p.read_text())
    codes = {i.code for i in validate_vault(vault)}
    assert {"parse_error", "duplicate_id"} <= codes
    assert (vault.root / "00_Inbox" / "mine.md").read_text().startswith("just a personal")  # untouched


def test_unresolved_source_is_a_warning(vault):
    o = KnowledgeObject(id="topic-x", type="topic", title="X")
    temporal.add_fact(o, "f", confidence=C.INFERRED, evidence=[Evidence(source_id="src-missing")])
    assert any(i.code == "unresolved_source" for i in validate_object(o, vault.registry, {"topic-x"}))


# ---------- change tracking / transactions ----------
def test_runs_are_identifiable_and_viewable(seeded):
    v, runs = seeded
    rec = v.view_changes(runs["update"])
    assert [c["action"] for c in rec["changes"]] == ["update"] and rec["changes"][0]["object_id"] == "pref-coffee-roast"
    assert rec["changes"][0]["before_sha256"] != rec["changes"][0]["after_sha256"]
    created = v.view_changes(runs["seed"])["changes"]
    assert len(created) == 15 and all(c["action"] == "create" for c in created)
    log = __import__("subprocess").run(["git", "-C", str(v.root), "log", "--oneline"], capture_output=True, text=True).stdout
    assert runs["seed"] in log and runs["update"] in log


def test_failed_transaction_rolls_back_everything(seeded):
    v, _ = seeded
    before = (v.root / "41_Preferences" / "Coffee roast.md").read_bytes()
    n_runs = len(v.list_runs())
    with pytest.raises(RuntimeError):
        with v.transaction("t", "will fail") as tx:
            o = tx.get("pref-coffee-roast")
            temporal.add_fact(o, "extra", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
            tx.touch(o)
            tx._write_all()
            tx.create("topic", "Ghost")
            tx._write_all()
            raise RuntimeError("boom")
    assert (v.root / "41_Preferences" / "Coffee roast.md").read_bytes() == before
    assert not list(v.root.rglob("Ghost.md")) and len(v.list_runs()) == n_runs


def test_concurrent_edit_in_obsidian_is_detected_not_overwritten(seeded):
    v, _ = seeded
    p = v.root / "41_Preferences" / "Coffee roast.md"
    with pytest.raises(VaultConflict):
        with v.transaction("t", "stale") as tx:
            o = tx.get("pref-coffee-roast")
            p.write_text(p.read_text() + "\nedited meanwhile\n")
            temporal.add_fact(o, "z", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
            tx.touch(o)
    assert "edited meanwhile" in p.read_text()


def test_noop_transaction_records_no_changes(seeded):
    v, _ = seeded
    with v.transaction("t", "nothing") as tx:
        tx.get("pref-coffee-roast")
    assert v.list_runs()[-1]["changes"] == []


def test_unknown_type_and_duplicate_id_rejected(vault):
    with vault.transaction("t", "x") as tx:
        with pytest.raises(ValueError, match="unknown object type"):
            tx.create("spaceship", "X")
        tx.create("topic", "A", id="topic-a")
        with pytest.raises(ValueError, match="already exists"):
            tx.create("topic", "B", id="topic-a")


def test_title_with_illegal_filename_chars_and_collisions(vault):
    with vault.transaction("t", "names") as tx:
        a = tx.create("topic", "What/Why: a #test?")
        b = tx.create("topic", "What/Why: a #test?")
    assert a.id != b.id and len(list((vault.root / "13_Reference").glob("What-Why*.md"))) == 2
    assert validate_vault(vault) == []


def test_render_template_contains_enum_hints():
    s = SchemaRegistry.from_dir(BUILTIN_DIR).get("trip")
    assert "one of: idea, planned" in render_template(s)


def test_rollback_never_clobbers_a_concurrent_user_edit(seeded):
    v, _ = seeded
    p = v.root / "41_Preferences" / "Coffee roast.md"
    with pytest.raises(VaultConflict):
        with v.transaction("t", "stale") as tx:
            o = tx.get("pref-coffee-roast")
            tx.touch(o)                       # snapshot taken BEFORE the user's edit
            p.write_text(p.read_text() + "\nuser edit after snapshot\n")
            temporal.add_fact(o, "z", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
    assert "user edit after snapshot" in p.read_text()


def test_upgrade_schemas_adds_missing_builtin_types_without_overwriting_edits(vault):
    (vault.root / "_System" / "Schemas" / "agent.yaml").unlink()
    (vault.root / "_System" / "Templates" / "AI Agent.md").unlink()
    edited = vault.root / "_System" / "Schemas" / "person.yaml"
    edited.write_text(edited.read_text() + "\n# my own comment\n")
    v = Vault(vault.root)
    assert "agent" not in v.registry.types()
    assert v.install_missing_schemas() == ["agent"] and "agent" in v.registry.types()
    assert "# my own comment" in edited.read_text() and (vault.root / "_System" / "Templates" / "AI Agent.md").exists()
    assert v.install_missing_schemas() == []


def test_organization_type_exists_and_is_resolvable_against_products(vault):
    assert "organization" in vault.registry.types()
    with vault.transaction("t", "org") as tx:
        tx.create("organization", "Chase", org_kind="bank", tags=[])
    from jangobrain.processor.resolve import EntityIndex
    assert EntityIndex(vault.scan()[0]).resolve("Chase", "product").object_id == "org-chase"


def test_migrate_type_moves_a_note_and_repoints_links_without_touching_other_notes(settings):
    from jangobrain.brain.actions import migrate_type
    v = Vault.init(settings.vault_dir)
    with v.transaction("t", "seed") as tx:
        a = tx.create("product", "Chase", tags=["x"])
        b = tx.create("topic", "Travel agency note")
        temporal.add_fact(a, "A bank.", confidence=C.EXPLICIT, origin=Origin.USER_STATED)
        temporal.add_relationship(b, "uses", a.id)
        tx.create("topic", "Chase mentions", body="This note mentions product-chase in passing.")      # text match must not matter
    migrate_type(settings, "product-chase", "organization", "org-chase", org_kind="bank")
    v = Vault(settings.vault_dir)
    assert "org-chase" in {o.id for o in v.all()} and "product-chase" not in {o.id for o in v.all()}
    assert v.get("org-chase").facts[0].statement == "A bank." and v.get("topic-travel-agency-note").relationships[0].target == "org-chase"
    assert {o.title for o in v.all()} >= {"Chase mentions", "Travel agency note"}                  # nothing else was removed
    from jangobrain.knowledge.validate import validate_vault
    assert validate_vault(v) == []


def test_merge_notes_combines_dedupes_filters_repoints_and_retires_exact_paths(settings):
    from jangobrain.brain.actions import merge_notes
    v = Vault.init(settings.vault_dir)
    with v.transaction("t", "seed") as tx:
        a = tx.create("person", "Alex Example", tags=["x"])
        b = tx.create("person", "Alexander Example", aliases=["JU"])
        for o, texts in ((a, ["Email is j@x.com.", "The email was sent from Example <u@g.com>", "Lives in VA."]), (b, ["Lives in VA.", "Has frequent flyer number XX 00000000000."])):
            for t in texts:
                temporal.add_fact(o, t, confidence=C.OBSERVED, evidence=[Evidence(source_id="src-1")])
        c = tx.create("topic", "Note about me")
        temporal.add_relationship(c, "about", a.id)
        tx.create("topic", "Mentions person-alex-example in text", body="person-alex-example appears in this body")
    merge_notes(settings, ["person-alex-example", "person-alexander-example"], "person", "person-alexander-jordan-example", "Alexander Jordan Example",
                aliases=["Alx"], drop_fact_patterns=[r"^The email was sent from", r"frequent flyer"], relationship_to_user="self",
                extra_facts=[("These names all refer to you.", "x")])
    v = Vault(settings.vault_dir)
    me = v.get("person-alexander-jordan-example")
    assert me.title == "Alexander Jordan Example" and {"Alx", "Alex Example", "Alexander Example", "JU"} <= set(me.aliases)
    assert [f.statement for f in me.facts] == ["Email is j@x.com.", "Lives in VA.", "These names all refer to you."] and me.facts[-1].origin.value == "user_stated"
    assert v.get("topic-note-about-me").relationships[0].target == "person-alexander-jordan-example"
    assert {"person-alex-example", "person-alexander-example"}.isdisjoint({o.id for o in v.all()}) and "topic-mentions-person-alex-example-in-text" in {o.id for o in v.all()}
    from jangobrain.knowledge.validate import validate_vault
    assert [i for i in validate_vault(v) if i.level == "error" or i.code == "dangling_relationship"] == []        # (src-1 is a fake citation)
