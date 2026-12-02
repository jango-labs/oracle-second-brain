import json

import pytest
from fastapi.testclient import TestClient

from jangobrain import review
from jangobrain.agents.registry import AgentProfile, install_defaults, load_profiles, route
from jangobrain.agents.runner import AgentRunner
from jangobrain.ai import provider as prov
from jangobrain.ai.fake import FakeProvider
from jangobrain.api.app import create_app
from jangobrain.auth import ensure_tokens, token_name
from jangobrain.brain.service import BrainService
from jangobrain.knowledge import temporal
from jangobrain.knowledge.models import Confidence as C, Evidence
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.vault import Vault
from jangobrain.processor import apply
from jangobrain.search.indexer import Indexer
from jangobrain.search.store import IndexStore
from jangobrain.secrets import MemorySecretStore


@pytest.fixture
def world(settings, conn):
    vault = Vault.init(settings.vault_dir)
    seed(vault)
    with vault.transaction("t", "home data") as tx:
        a = tx.create("home_asset", "Dishwasher", category="appliance", warranty_until="2027-03-01", tags=[])
        temporal.add_fact(a, "Dishwasher warranty expires on 2027-03-01.", confidence=C.OBSERVED, evidence=[Evidence(source_id="src-synth-0001")])
        tx.create("recipe", "Lemon Garlic Pasta", servings=4, tags=[])
    replies = {"text": "The dishwasher warranty expires 2027-03-01 [E1]."}
    fake = FakeProvider(lambda m, s: json.dumps({"proposals": [{"type": "reminder", "title": "Warranty check", "details": "Remind on 2027-02-01"}]})
                        if s and s.get("title") == "ProposalSet" else replies["text"])
    prov.set_provider_override(fake)
    Indexer(settings, conn, IndexStore(settings), fake, vault).sync()
    brain = BrainService(settings, conn, fake)
    yield type("W", (), {"brain": brain, "fake": fake, "settings": settings, "conn": conn, "vault": vault})
    prov.set_provider_override(None)


def test_five_profiles_with_required_fields():
    ps = load_profiles()
    assert set(ps) == {"productivity", "meals", "travel", "health", "home"}
    for p in ps.values():
        assert p.role and p.tools and p.knowledge_domains and p.action_boundaries and p.escalation and p.example_workflows


def test_profiles_are_data_and_user_edits_are_never_overwritten(settings):
    assert len(install_defaults(settings)) == 5
    f = settings.config_dir / "agents" / "meals.yaml"
    f.write_text(f.read_text().replace("Smart Meal Planner", "My Chef"))
    assert install_defaults(settings) == []
    assert load_profiles(settings)["meals"].name.startswith("My Chef")


def test_unknown_tool_in_profile_is_rejected():
    with pytest.raises(ValueError, match="unknown tools"):
        AgentProfile(id="x", name="x", description="x", role="x", keywords=[], tools=["delete_everything"], knowledge_domains=[],
                     action_boundaries=[], escalation=[])


def test_no_agent_has_write_tools_or_unlimited_protected_access():
    for p in load_profiles().values():
        assert not [t for t in p.tools if t.startswith(("send", "delete", "write", "create", "book", "buy"))]
        assert set(p.protected_categories) <= {"health"}


def test_routing_is_explainable_and_falls_back_to_general():
    ps = load_profiles()
    assert route("What's the warranty on the dishwasher and when is maintenance due?", ps)[0] == "home"
    assert route("Plan dinner recipes and a grocery list for the week", ps)[0] == "meals"
    assert route("What does my Lisbon hotel booking say about the trip?", ps)[0] == "travel"
    assert route("What coffee do I like?", ps)[0] is None


def test_agent_answers_from_shared_brain_within_its_domains(world):
    runner = AgentRunner(world.brain)
    home = load_profiles()["home"]
    ev = list(runner.ask_stream(home, "when does the dishwasher warranty expire"))
    assert ev[0]["agent"] == "home" and ev[0]["evidence"][0]["object_id"] == "home-dishwasher" and ev[-1]["found"]
    # the same question to the meals agent does not see home assets: no separate memories, just scoped views of ONE brain
    meals = list(runner.ask_stream(load_profiles()["meals"], "when does the dishwasher warranty expire"))
    assert all(e["object_id"] != "home-dishwasher" for e in meals[0]["evidence"])
    assert [e["object_id"] for e in list(runner.ask_stream(load_profiles()["meals"], "lemon garlic pasta"))[0]["evidence"]][0] == "recipe-lemon-garlic-pasta"


def test_agent_with_nothing_relevant_says_it_could_not_find_it(world):
    ev = list(AgentRunner(world.brain).ask_stream(load_profiles()["meals"], "zanzibar cryptozoology submarine"))
    assert ev[-1]["found"] is False and "couldn't find" in ev[-1]["answer"]


def test_actions_are_proposals_in_the_review_queue_and_approval_executes_nothing(world):
    ev = list(AgentRunner(world.brain).ask_stream(load_profiles()["home"], "remind me before the dishwasher warranty expires"))
    done = ev[-1]
    assert done["proposals"] and done["proposals"][0]["type"] == "reminder"
    item = review.list_items(world.conn)[0]
    assert item["kind"] == "agent_action" and item["payload"]["agent"] == "home"
    out = apply.decide(world.settings, world.conn, item["id"], {"action": "approve"})
    assert out["executed"] is False


def test_no_independent_agent_memory_exists(world, settings):
    import sqlite3
    runner = AgentRunner(world.brain)
    list(runner.ask_stream(load_profiles()["home"], "dishwasher warranty"))
    assert not list(settings.root.rglob("*agent*memory*"))
    tables = {r[0] for r in sqlite3.connect(settings.db_path).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not [t for t in tables if "agent" in t]


@pytest.fixture
def api(settings, conn, world):
    st = MemorySecretStore()
    ensure_tokens(st)
    with TestClient(create_app(settings, st)) as c:
        c.tok = {s: {"Authorization": f"Bearer {st.get(token_name(s))}"} for s in ("admin", "read")}
        yield c


def test_api_auto_routing_and_agent_listing(api):
    assert len(api.get("/v1/agents", headers=api.tok["read"]).json()) == 5
    assert api.post("/v1/agents/route", json={"question": "grocery list for dinner"}, headers=api.tok["read"]).json()["agent"] == "meals"
    r = api.post("/v1/ask", headers=api.tok["admin"], json={"question": "when does the dishwasher warranty expire", "agent": "auto"})
    ev = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    assert any(e["type"] == "agent" and e["id"] == "home" for e in ev) and ev[-1]["agent"] == "home"
    assert api.post("/v1/agents/home/ask", json={"question": "x"}, headers=api.tok["read"]).status_code == 403
    assert api.post("/v1/agents/nobody/ask", json={"question": "x"}, headers=api.tok["admin"]).status_code == 404
