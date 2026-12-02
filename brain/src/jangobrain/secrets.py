"""Secrets abstraction. Credentials are never read from config files or source.

Backends: macOS Keychain (via the `security` CLI), environment variables
(JANGO_SECRET_<NAME>), and an in-memory store for tests.
"""
from __future__ import annotations

import os
import subprocess
from typing import Protocol

SERVICE = "com.jango.brain"


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


class MemorySecretStore:
    def __init__(self) -> None:
        self._d: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self._d.get(name)

    def set(self, name: str, value: str) -> None:
        self._d[name] = value

    def delete(self, name: str) -> None:
        self._d.pop(name, None)


class EnvSecretStore:
    """Read-only. JANGO_SECRET_FOO_BAR -> name 'foo_bar'."""

    def get(self, name: str) -> str | None:
        return os.environ.get(f"JANGO_SECRET_{name.upper()}")

    def set(self, name: str, value: str) -> None:
        raise NotImplementedError("environment secrets are read-only")

    def delete(self, name: str) -> None:
        raise NotImplementedError("environment secrets are read-only")


class KeychainSecretStore:
    """macOS login Keychain via /usr/bin/security.

    Known limitation: `set` passes the value on the command line, so it is
    briefly visible to other processes of the same user. Acceptable for this
    single-user machine; use the Keychain Access app for highly sensitive values.
    """

    def __init__(self, service: str = SERVICE) -> None:
        self.service = service

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["/usr/bin/security", *args], capture_output=True, text=True, timeout=15)

    def get(self, name: str) -> str | None:
        r = self._run("find-generic-password", "-s", self.service, "-a", name, "-w")
        return r.stdout.rstrip("\n") if r.returncode == 0 else None

    def set(self, name: str, value: str) -> None:
        r = self._run("add-generic-password", "-U", "-s", self.service, "-a", name, "-w", value)
        if r.returncode != 0:
            raise RuntimeError(f"keychain set failed: {r.stderr.strip()}")

    def delete(self, name: str) -> None:
        self._run("delete-generic-password", "-s", self.service, "-a", name)


class ChainedSecretStore:
    """Environment first (explicit override), then Keychain. Writes go to the Keychain."""

    def __init__(self, *stores: SecretStore, writer: SecretStore | None = None) -> None:
        self.stores = stores
        self.writer = writer or stores[-1]

    def get(self, name: str) -> str | None:
        for s in self.stores:
            v = s.get(name)
            if v is not None:
                return v
        return None

    def set(self, name: str, value: str) -> None:
        self.writer.set(name, value)

    def delete(self, name: str) -> None:
        self.writer.delete(name)


def default_secret_store() -> SecretStore:
    kc = KeychainSecretStore()
    return ChainedSecretStore(EnvSecretStore(), kc, writer=kc)
