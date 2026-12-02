import uuid

import pytest

from jangobrain.secrets import ChainedSecretStore, EnvSecretStore, KeychainSecretStore, MemorySecretStore


def test_memory_roundtrip():
    s = MemorySecretStore()
    assert s.get("a") is None
    s.set("a", "1")
    assert s.get("a") == "1"
    s.delete("a")
    assert s.get("a") is None


def test_env_store(monkeypatch):
    monkeypatch.setenv("JANGO_SECRET_FOO", "bar")
    assert EnvSecretStore().get("foo") == "bar"
    with pytest.raises(NotImplementedError):
        EnvSecretStore().set("foo", "x")


def test_chain_prefers_first_and_writes_to_writer(monkeypatch):
    monkeypatch.setenv("JANGO_SECRET_K", "from-env")
    mem = MemorySecretStore()
    c = ChainedSecretStore(EnvSecretStore(), mem, writer=mem)
    assert c.get("k") == "from-env"
    c.set("other", "v")
    assert mem.get("other") == "v" and c.get("other") == "v"


@pytest.mark.keychain
def test_real_keychain_roundtrip():
    svc = f"com.jango.brain.test.{uuid.uuid4().hex[:8]}"
    kc = KeychainSecretStore(service=svc)
    try:
        assert kc.get("probe") is None
        kc.set("probe", "s3cret value")
        assert kc.get("probe") == "s3cret value"
    finally:
        kc.delete("probe")
    assert kc.get("probe") is None
