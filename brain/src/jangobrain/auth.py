"""Bearer-token authorization with scopes. Tokens live in the secret store (Keychain), never in config or code.

admin   - everything under /v1
read    - read-only retrieval (used by the MCP adapter / Claude Desktop): search, entities, sources, timeline, health
capture - only POST /v1/capture/*  (the token given to the iPhone/iPad Shortcut)
/health is open (reveals no content). The perimeter is Tailscale; tokens protect against other tailnet devices/apps.
"""
from __future__ import annotations

import hmac
import secrets
import time

from fastapi import Header, HTTPException, Request

from .secrets import SecretStore

SCOPES = ("admin", "read", "capture")
ALLOWED = {"admin": {"admin"}, "read": {"admin", "read"}, "capture": {"admin", "capture"}}
CACHE_TTL = 30.0


def token_name(scope: str) -> str:
    return f"api_token_{scope}"


def ensure_tokens(store: SecretStore) -> dict[str, bool]:
    """Create any missing token. Returns {scope: created_now}. Never prints or logs token values."""
    created = {}
    if store.get("ui_cookie_secret") is None:                  # signs the short-lived Protected-unlock cookie in Jango AI
        store.set("ui_cookie_secret", secrets.token_urlsafe(32))
    for scope in SCOPES:
        if store.get(token_name(scope)) is None:
            store.set(token_name(scope), secrets.token_urlsafe(32))
            created[scope] = True
        else:
            created[scope] = False
    return created


def rotate_token(store: SecretStore, scope: str) -> str:
    value = secrets.token_urlsafe(32)
    store.set(token_name(scope), value)
    return value


class TokenAuth:
    def __init__(self, store: SecretStore):
        self.store = store
        self._cache: dict[str, str | None] = {}
        self._loaded = 0.0

    def _load(self, force: bool = False) -> None:
        if force and time.monotonic() - self._loaded < 5:  # throttle Keychain lookups on bad tokens
            return
        self._cache = {s: self.store.get(token_name(s)) for s in SCOPES}
        self._loaded = time.monotonic()

    def scope_of(self, presented: str | None) -> str | None:
        if not presented:
            return None
        if not self._loaded or time.monotonic() - self._loaded > CACHE_TTL:
            self._loaded = 0.0
            self._load()                      # rotation/revocation takes effect within CACHE_TTL seconds
        for attempt in (0, 1):
            for scope in SCOPES:  # compare against every scope: constant-time, no early exit on length
                want = self._cache.get(scope)
                if want and hmac.compare_digest(want.encode(), presented.encode()):
                    return scope
            if attempt == 0:
                self._load(force=True)  # token may have been rotated since startup
        return None


def require(scope: str):
    """FastAPI dependency factory. `capture` endpoints also accept the admin token."""

    def dep(request: Request, authorization: str | None = Header(default=None)) -> str:
        presented = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
        got = request.app.state.auth.scope_of(presented)
        if got is None:
            raise HTTPException(401, "missing or invalid bearer token", headers={"WWW-Authenticate": "Bearer"})
        if got not in ALLOWED[scope]:
            raise HTTPException(403, f"token scope '{got}' may not access this endpoint")
        return got

    return dep
