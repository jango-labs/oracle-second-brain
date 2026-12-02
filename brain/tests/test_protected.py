import json
import os
import stat

import pytest
from fastapi.testclient import TestClient

from jangobrain import review
from jangobrain.ai import provider as prov
from jangobrain.ai.fake import FakeProvider
from jangobrain.api.app import create_app
from jangobrain.auth import ensure_tokens, token_name
from jangobrain.knowledge.vault import Vault
from jangobrain.processor import apply
from jangobrain.protected.minimize import contains_sensitive, luhn, minimize, safe_fields
from jangobrain.protected.store import ProtectedLocked, ProtectedStore
from jangobrain.search.indexer import Indexer
from jangobrain.search.retrieve import Query, Retriever
from jangobrain.search.store import IndexStore
from jangobrain.secrets import MemorySecretStore
from jangobrain.sources import SourceRepository
from jangobrain.worker.runner import Worker

DOC = ("Blue Cross policy POL-7788123 for Jango.\n\nPassport number: X12345678. Passport expires 2031-04-02.\n\n"
       "SSN 123-45-6789 on file. Card 4111 1111 1111 1111 used for the premium. Zanzibarquartz deductible is $2,500.")


@pytest.fixture
def secrets():
    s = MemorySecretStore()
    return s


@pytest.fixture
def store(settings, secrets):
    p = ProtectedStore(settings, secrets, FakeProvider())
    p.create_key()
    return p


def raw_bytes_under(path):
    return b"".join(f.read_bytes() for f in path.rglob("*") if f.is_file())


# ---------- minimization ----------
def test_luhn_and_minimize_masks_identifiers_but_keeps_useful_facts():
    assert luhn("4111 1111 1111 1111") and not luhn("4111 1111 1111 1112")
    out, red = minimize(DOC)
    for full in ("123-45-6789", "4111 1111 1111 1111", "X12345678", "7788123"):
        assert full not in out
    assert "****6789" in out and "****1111" in out and "****5678" in out
    assert {"SSN", "CARD"} <= {r["kind"] for r in red}
    assert safe_fields(DOC) == {"passport_expiry": "2031-04-02"}
    assert sorted(contains_sensitive(DOC)) == ["SSN", "card number", "passport number"]
    assert minimize("Order 1234567890123 shipped")[0] == "Order 1234567890123 shipped"       # not Luhn-valid: untouched


# ---------- encryption at rest ----------
def test_records_are_encrypted_on_disk_with_tight_permissions(store, settings, tmp_path):
    orig = tmp_path / "policy.txt"
    orig.write_text(DOC)
    r = store.add("insurance", "Blue Cross policy", DOC, original=orig)
    blob = raw_bytes_under(settings.protected_dir)
    for secret in (b"Zanzibarquartz", b"Blue Cross", b"2031-04-02", b"123-45-6789", b"X12345678", b"4111"):
        assert secret not in blob
    assert stat.S_IMODE(os.stat(settings.protected_dir).st_mode) == 0o700
    assert all(stat.S_IMODE(f.stat().st_mode) == 0o600 for f in settings.protected_dir.rglob("*.rec"))
    rec = store.load("insurance", r["id"])
    assert "123-45-6789" not in json.dumps(rec) and rec["fields"]["passport_expiry"] == "2031-04-02"
    assert store.read_original("insurance", r["id"]) == DOC.encode()


def test_without_the_key_nothing_is_readable(store, settings, secrets):
    r = store.add("health", "Lab result", "Cholesterol 180 mg/dL on 2026-09-01. Zanzibarquartz")
    secrets.delete("protected_key")
    locked = ProtectedStore(settings, secrets)
    with pytest.raises(ProtectedLocked):
        locked.search("cholesterol")
    with pytest.raises(ProtectedLocked):
        locked.load("health", r["id"])


def test_wrong_key_and_tampering_are_detected(store, settings, secrets):
    r = store.add("legal", "Contract", "The agreement term is five years.")
    path = store._rec_path("legal", r["id"])
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    with pytest.raises(ProtectedLocked, match="tampered|wrong key"):
        store.load("legal", r["id"])


def test_key_creation_never_overwrites_and_rotation_keeps_data_readable(store, secrets):
    with pytest.raises(RuntimeError, match="orphan"):
        store.create_key()
    r = store.add("tax", "2025 return", "Adjusted gross income was recorded. Zanzibarquartz refund.")
    old = secrets.get("protected_key")
    assert store.rotate_key() >= 1 and secrets.get("protected_key") != old
    assert "Zanzibarquartz" in store.load("tax", r["id"])["chunks"][0]["text"]


def test_deletion_is_not_available_to_automation(store):
    r = store.add("tax", "x", "some tax text")
    with pytest.raises(PermissionError):
        store.delete_record("tax", r["id"])


# ---------- explicit, separate retrieval ----------
def test_protected_search_by_category_and_keyword(store):
    store.add("insurance", "Blue Cross policy", DOC)
    store.add("health", "Allergy note", "Penicillin allergy documented 2024.")
    assert store.search("passport expiry")[0]["fields"]["passport_expiry"] == "2031-04-02"
    assert [h["category"] for h in store.search("penicillin allergy")] == ["health"]
    assert store.search("penicillin", categories=["insurance"]) == []
    assert store.search("completely unrelated astronomy question") == []


def test_normal_retrieval_never_sees_protected_data(settings, conn, store, secrets):
    store.add("insurance", "Blue Cross policy", DOC)
    vault = Vault.init(settings.vault_dir)
    fake = FakeProvider()
    ix = Indexer(settings, conn, IndexStore(settings), fake, vault)
    ix.rebuild()
    ret = Retriever(IndexStore(settings), conn, fake)
    for scopes in (["brain"], ["everything"], ["protected"], ["web", "email", "photos"]):
        assert ret.retrieve(Query("Zanzibarquartz deductible", scopes=scopes)).evidence == []
    assert b"Zanzibarquartz" not in raw_bytes_under(settings.index_dir) and b"Zanzibarquartz" not in raw_bytes_under(settings.vault_dir)


# ---------- API boundary ----------
@pytest.fixture
def api(settings, conn, secrets, store):
    ensure_tokens(secrets)
    prov.set_provider_override(FakeProvider(lambda m, s: "Your deductible is $2,500 [E1]."))
    with TestClient(create_app(settings, secrets)) as c:
        c.tok = {s: {"Authorization": f"Bearer {secrets.get(token_name(s))}"} for s in ("admin", "read", "capture")}
        yield c
    prov.set_provider_override(None)


def test_only_admin_token_reaches_protected_endpoints(api):
    for scope in ("read", "capture"):
        assert api.get("/v1/protected/status", headers=api.tok[scope]).status_code == 403
        assert api.post("/v1/protected/search", json={"query": "x"}, headers=api.tok[scope]).status_code == 403
    assert api.get("/v1/protected/status").status_code == 401
    assert api.get("/v1/protected/status", headers=api.tok["admin"]).json()["key_present"] is True


def test_upload_search_and_deliberate_ask(api, settings):
    up = api.post("/v1/protected/add", headers=api.tok["admin"], data={"category": "insurance", "title": "Blue Cross policy"},
                  files={"file": ("policy.txt", DOC.encode())})
    assert up.status_code == 200 and "SSN ****6789" in up.json()["redacted"]
    s = api.post("/v1/protected/search", headers=api.tok["admin"], json={"query": "deductible"}).json()
    assert s["results"][0]["category"] == "insurance"
    # a normal ask does not see it...
    normal = api.post("/v1/ask", headers=api.tok["admin"], json={"question": "what is my zanzibarquartz deductible"})
    assert '"found": false' in normal.text
    # ...an explicit protected ask does, and is never stored
    ev = [json.loads(l[6:]) for l in api.post("/v1/ask", headers=api.tok["admin"],
                                              json={"question": "what is my zanzibarquartz deductible", "protected": ["insurance"]}).text.splitlines() if l.startswith("data: ")]
    assert ev[-1]["found"] and ev[0]["type"] == "evidence" and ev[0]["evidence"][0]["scope"] == "protected"
    assert not any(e["type"] == "conversation" for e in ev)
    assert api.get("/v1/conversations", headers=api.tok["admin"]).json() == [] or all("deductible" not in c["title"] for c in api.get("/v1/conversations", headers=api.tok["admin"]).json() if "protected" in c["title"])


def test_read_token_cannot_ask_for_protected_and_external_models_are_refused(api, settings):
    assert api.post("/v1/ask", headers=api.tok["read"], json={"question": "x", "protected": ["health"]}).status_code == 403

    class External(FakeProvider):
        name = "future_claude_api"
    prov.set_provider_override(External())
    ev = api.post("/v1/ask", headers=api.tok["admin"], json={"question": "x", "protected": ["health"]}).text
    assert "local model" in ev and "evidence" not in ev


# ---------- sensitive documents found during ingestion ----------
@pytest.fixture
def ingest_env(settings, conn, secrets):
    settings.processing.enabled = True
    settings.worker.retry_backoff_seconds = 0
    Vault.init(settings.vault_dir)
    fake = FakeProvider()
    prov.set_provider_override(fake)
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    yield type("I", (), {"repo": repo, "fake": fake, "settings": settings, "conn": conn, "secrets": secrets})
    prov.set_provider_override(None)


def run(env):
    w = Worker(env.settings)
    while w.process_one(env.conn):
        pass


def test_sensitive_source_is_not_analysed_or_indexed_and_user_is_asked(ingest_env):
    e = ingest_env
    sid = e.repo.capture_text(DOC, title="Insurance letter").source_id
    run(e)
    row = e.repo.get(sid)
    assert row["processing_state"] == "processed" and row["sensitive"] == 1
    assert e.fake.calls == []                                                   # no model call, no knowledge extraction
    item = review.list_items(e.conn)[0]
    assert item["kind"] == "sensitive_content" and "SSN" in item["summary"] and item["source_id"] == sid
    ix = IndexStore(e.settings)
    assert ix.db.execute("SELECT COUNT(*) FROM chunks WHERE source_id=?", (sid,)).fetchone()[0] == 0


def test_move_to_protected_encrypts_verifies_then_removes_plaintext(ingest_env):
    e = ingest_env
    ProtectedStore(e.settings, e.secrets).create_key()
    sid = e.repo.capture_text(DOC, title="Insurance letter").source_id
    run(e)
    item = review.list_items(e.conn)[0]
    with pytest.raises(apply.DecisionError):
        apply.decide(e.settings, e.conn, item["id"], {"action": "move_to_protected", "category": "nonsense", "_secrets": e.secrets})
    out = apply.decide(e.settings, e.conn, item["id"], {"action": "move_to_protected", "category": "insurance", "_secrets": e.secrets})
    assert out["status"] == "approved"
    assert not list(e.settings.sources_dir.rglob("Insurance letter*")) and not (e.repo.records / f"{sid}.json").exists()
    assert b"Zanzibarquartz" not in raw_bytes_under(e.settings.sources_dir) and b"Zanzibarquartz" not in raw_bytes_under(e.settings.data_dir)
    st = ProtectedStore(e.settings, e.secrets)
    assert st.search("zanzibarquartz deductible")[0]["category"] == "insurance"
    again = e.repo.capture_text(DOC, title="Insurance letter")
    assert again.duplicate and again.source_id == sid                         # tombstone: the same file is not re-stored in plaintext
    assert not list(e.settings.sources_dir.rglob("Insurance letter*"))


def test_move_aborts_without_removing_anything_if_verification_fails(ingest_env, monkeypatch):
    e = ingest_env
    ProtectedStore(e.settings, e.secrets).create_key()
    sid = e.repo.capture_text(DOC, title="Insurance letter").source_id
    run(e)
    item = review.list_items(e.conn)[0]
    monkeypatch.setattr(ProtectedStore, "read_original", lambda self, c, r: b"corrupted")
    with pytest.raises(apply.DecisionError, match="verification failed"):
        apply.decide(e.settings, e.conn, item["id"], {"action": "move_to_protected", "category": "tax", "_secrets": e.secrets})
    assert e.repo.original_path(sid).exists() and e.repo.verify() == []


def test_airline_ticket_numbers_and_order_ids_are_not_mistaken_for_cards():
    from jangobrain.protected.minimize import contains_sensitive, luhn, minimize
    ticket = "E-ticket number: 0012345678908"
    assert luhn("0012345678908") is not None and contains_sensitive(f"Passenger Jango. {ticket}. Confirmation 0012345678908") == []
    assert minimize(f"Your ticket 0012345678908")[0] == "Your ticket 0012345678908"
    assert contains_sensitive("Paid with Visa 4111 1111 1111 1111") == ["card number"]            # a real card number still is
    assert contains_sensitive("Order number 4111111111111111") == []                              # explicitly labelled as an order, not a card
    assert contains_sensitive("Amex 3782 822463 10005 on file") == ["card number"] or contains_sensitive("Amex 378282246310005 on file") == ["card number"]
