"""PhotoVault integration: a read-only HTTP client for PhotoVault's local API (contract in docs/PHOTOVAULT.md).

PhotoVault stays authoritative for final edited JPEGs. The Brain stores NO copies: it asks PhotoVault, shows references, and never
touches PhotoVault's database or files. Lightroom RAW files are rejected here and at the source repository."""
from __future__ import annotations

import httpx

RAW_EXT = {".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng", ".raf", ".orf", ".rw2", ".pef", ".srw", ".3fr", ".iiq", ".x3f", ".rwl",
           ".lrcat", ".lrdata", ".lrlibrary", ".lrtemplate"}
FIELDS = ("id", "filename", "title", "date", "location", "subjects", "people", "camera", "lens", "exif", "keywords", "description", "trip", "url")


def is_raw(name: str) -> bool:
    n = name.lower()
    return any(n.endswith(e) for e in RAW_EXT)


class PhotoVaultClient:
    def __init__(self, base_url: str, client: httpx.Client | None = None, token: str | None = None, timeout: float = 8.0):
        self.base_url = base_url.rstrip("/")
        self.http = client or httpx.Client(base_url=self.base_url, timeout=timeout)
        self.token = token

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def search(self, query: str, limit: int = 10) -> dict:
        try:
            r = self.http.get("/photos/search", params={"q": query, "limit": limit}, headers=self._headers())
        except httpx.HTTPError as e:
            return {"available": False, "note": f"PhotoVault is not reachable ({type(e).__name__}).", "photos": []}
        if r.status_code >= 400:
            return {"available": False, "note": f"PhotoVault returned HTTP {r.status_code}.", "photos": []}
        photos = []
        for p in r.json().get("photos", []):
            if is_raw(p.get("filename", "")):
                continue                                   # final edited JPEGs only
            photos.append({k: p.get(k) for k in FIELDS if p.get(k) not in (None, "", [])})
        return {"available": True, "photos": photos[:limit]}

    def get(self, photo_id: str) -> dict | None:
        try:
            r = self.http.get(f"/photos/{photo_id}", headers=self._headers())
        except httpx.HTTPError:
            return None
        return None if r.status_code >= 400 else r.json()
