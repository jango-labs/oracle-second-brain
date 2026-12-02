"""Safe HTTP fetching for user-submitted URLs: public hosts only, bounded size/time/redirects."""
from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urljoin, urlparse

import httpx

MAX_BYTES = 25 * 1024 * 1024
MAX_REDIRECTS = 5
USER_AGENT = "JangoBrain/0.1 (personal archive; user-initiated capture)"


class FetchError(Exception):
    """Permanent problem with the URL (blocked, 4xx, unsupported). Retrying will not help."""


class TransientFetchError(Exception):
    """Network trouble worth retrying."""


def default_resolver(host: str) -> list[str]:
    return list({ai[4][0] for ai in socket.getaddrinfo(host, None)})


Resolver = Callable[[str], list[str]]
resolver: Resolver = default_resolver                      # tests may replace
client_factory: Callable[[], httpx.Client] = lambda: httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=False)


def assert_public(url: str) -> None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise FetchError("only http(s) URLs with a hostname are allowed")
    try:
        ips = resolver(p.hostname)
    except OSError as e:
        raise TransientFetchError(f"cannot resolve {p.hostname}: {e}") from e
    for ip in ips:
        a = ipaddress.ip_address(ip)
        if a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified:
            raise FetchError(f"{p.hostname} resolves to a non-public address; refusing to fetch (protects local services)")


def fetch(url: str, max_bytes: int = MAX_BYTES) -> tuple[bytes, str, str]:
    """-> (body, content_type, final_url). Each redirect hop is re-validated."""
    cur = url
    with client_factory() as c:
        for _ in range(MAX_REDIRECTS + 1):
            assert_public(cur)
            try:
                with c.stream("GET", cur) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        cur = urljoin(cur, r.headers["location"])
                        continue
                    if r.status_code in (429, 500, 502, 503, 504):
                        raise TransientFetchError(f"HTTP {r.status_code}")
                    if r.status_code >= 400:
                        raise FetchError(f"HTTP {r.status_code} - the page is unavailable or requires login")
                    body = bytearray()
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > max_bytes:
                            raise FetchError(f"content larger than {max_bytes // (1024 * 1024)} MB; not captured automatically")
                    return bytes(body), r.headers.get("content-type", "").split(";")[0].strip().lower(), cur
            except httpx.TimeoutException as e:
                raise TransientFetchError(f"timeout: {type(e).__name__}") from e
            except httpx.TransportError as e:
                raise TransientFetchError(f"network error: {type(e).__name__}") from e
    raise FetchError("too many redirects")
