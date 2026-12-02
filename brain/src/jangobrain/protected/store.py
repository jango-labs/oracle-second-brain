"""Protected repository: AES-256-GCM encrypted records for Health, Finance, Insurance, Tax, Legal and Identity.

- The key lives only in the macOS Keychain (secret 'protected_key'); files on disk are ciphertext.
- Retrieval uses its OWN in-memory scoring over decrypted records: no plaintext index, no shared LanceDB/FTS tables.
- Nothing here is reachable from normal search; callers must request it explicitly (see api/routes_protected.py).
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import secrets as pysecrets
import uuid
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..config import Settings
from ..secrets import SecretStore
from .minimize import minimize, safe_fields

CATEGORIES = ("health", "finance", "insurance", "tax", "legal", "identity")
MAGIC = b"JPB1"
KEY_NAME = "protected_key"


class ProtectedLocked(RuntimeError):
    """No key available (e.g. Keychain locked/missing): protected data stays sealed."""


class ProtectedStore:
    def __init__(self, settings: Settings, secrets: SecretStore, provider=None):
        self.dir = settings.protected_dir
        self.secrets, self.provider = secrets, provider
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)

    # ---- keys & crypto ----
    def has_key(self) -> bool:
        return self.secrets.get(KEY_NAME) is not None

    def create_key(self) -> None:
        if self.has_key():
            raise RuntimeError("a protected key already exists; refusing to overwrite it (that would orphan existing data)")
        self.secrets.set(KEY_NAME, base64.b64encode(pysecrets.token_bytes(32)).decode())

    def _key(self) -> bytes:
        v = self.secrets.get(KEY_NAME)
        if not v:
            raise ProtectedLocked("protected store is locked: no key in the Keychain")
        return base64.b64decode(v)

    def _seal(self, data: bytes, aad: str) -> bytes:
        nonce = pysecrets.token_bytes(12)
        return MAGIC + nonce + AESGCM(self._key()).encrypt(nonce, data, aad.encode())

    def _open(self, blob: bytes, aad: str) -> bytes:
        if blob[:4] != MAGIC:
            raise ValueError("not a protected file")
        try:
            return AESGCM(self._key()).decrypt(blob[4:16], blob[16:], aad.encode())
        except InvalidTag as e:
            raise ProtectedLocked("cannot decrypt (wrong key or tampered file)") from e

    def _write(self, path: Path, blob: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        os.replace(tmp, path)

    # ---- records ----
    def _rec_path(self, category: str, rid: str) -> Path:
        return self.dir / category / f"{rid}.rec"

    def add(self, category: str, title: str, text: str, *, original: Path | None = None, note: str | None = None, locators: list[str] | None = None) -> dict:
        if category not in CATEGORIES:
            raise ValueError(f"category must be one of {CATEGORIES}")
        if not text.strip():
            raise ValueError("nothing to store")
        clean, redactions = minimize(text)
        fields = safe_fields(text)                 # computed on the original, stored without the identifiers
        paras = [p.strip() for p in re.split(r"\n\s*\n", clean) if p.strip()]
        chunks, buf = [], ""
        for p in paras:
            if len(buf) + len(p) > 900 and buf:
                chunks.append(buf)
                buf = ""
            buf += ("\n\n" if buf else "") + p
        if buf:
            chunks.append(buf)
        rid = "prot-" + uuid.uuid4().hex[:12]
        vecs = None
        if self.provider is not None:
            try:
                vecs = self.provider.embed([f"{title}\n{c}" for c in chunks], "document")
            except Exception:  # noqa: BLE001 - embeddings are optional; keyword retrieval still works
                vecs = None
        rec = {"id": rid, "category": category, "title": title, "created_at": datetime.now(UTC).isoformat(timespec="seconds"), "note": note,
               "fields": fields, "redactions": redactions, "chunks": [{"text": c, "locator": (locators[i] if locators and i < len(locators) else f"part {i + 1}")}
                                                                       for i, c in enumerate(chunks)],
               "embeddings": vecs, "has_original": original is not None}
        self._write(self._rec_path(category, rid), self._seal(json.dumps(rec).encode(), f"{category}/{rid}"))
        if original is not None:
            self._write(self.dir / category / f"{rid}.orig", self._seal(Path(original).read_bytes(), f"{category}/{rid}/orig"))
        return {"id": rid, "category": category, "title": title, "chunks": len(chunks), "redacted": [f"{r['kind']} ****{r['last4']}" for r in redactions],
                "fields": fields, "embedded": vecs is not None}

    def load(self, category: str, rid: str) -> dict:
        return json.loads(self._open(self._rec_path(category, rid).read_bytes(), f"{category}/{rid}"))

    def list(self, categories: list[str] | None = None) -> list[dict]:
        """Titles/categories only (still requires the key: nothing is readable without it)."""
        out = []
        for cat in categories or CATEGORIES:
            for p in sorted((self.dir / cat).glob("*.rec")) if (self.dir / cat).exists() else []:
                r = self.load(cat, p.stem)
                out.append({"id": r["id"], "category": cat, "title": r["title"], "created_at": r["created_at"], "fields": r["fields"]})
        return out

    def read_original(self, category: str, rid: str) -> bytes:
        return self._open((self.dir / category / f"{rid}.orig").read_bytes(), f"{category}/{rid}/orig")

    def delete_record(self, category: str, rid: str) -> None:
        raise PermissionError("deleting protected data requires explicit user action outside the automated system")

    # ---- retrieval (in memory only) ----
    def search(self, query: str, categories: list[str] | None = None, k: int = 5) -> list[dict]:
        terms = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 2]
        qv = None
        if self.provider is not None:
            try:
                qv = self.provider.embed([query], "query")[0]
            except Exception:  # noqa: BLE001
                qv = None
        hits = []
        for meta in self.list(categories):
            rec = self.load(meta["category"], meta["id"])
            for i, ch in enumerate(rec["chunks"]):
                text = (rec["title"] + " " + ch["text"] + " " + " ".join(f"{k} {v}" for k, v in rec["fields"].items())).lower()
                kw = sum(1 for t in terms if t in text) / max(1, len(terms))
                sem = 0.0
                if qv is not None and rec.get("embeddings"):
                    v = rec["embeddings"][i]
                    dot = sum(a * b for a, b in zip(qv, v))
                    sem = dot / ((math.sqrt(sum(a * a for a in qv)) * math.sqrt(sum(b * b for b in v))) or 1.0)
                score = kw + max(0.0, sem - 0.35)
                if kw > 0 or sem > 0.55:
                    hits.append({"score": round(score, 3), "record": rec["id"], "category": rec["category"], "title": rec["title"], "text": ch["text"],
                                 "locator": ch["locator"], "fields": rec["fields"]})
        return sorted(hits, key=lambda h: -h["score"])[:k]

    def rotate_key(self) -> int:
        """Re-encrypt everything under a fresh key. The new key replaces the old one in the Keychain only after all files are rewritten."""
        old_key = self._key()
        items = []
        for cat in CATEGORIES:
            for p in (self.dir / cat).glob("*.*") if (self.dir / cat).exists() else []:
                if p.suffix in (".rec", ".orig"):
                    aad = f"{cat}/{p.stem}" + ("/orig" if p.suffix == ".orig" else "")
                    items.append((p, aad, self._open(p.read_bytes(), aad)))
        new_key = base64.b64encode(pysecrets.token_bytes(32)).decode()
        self.secrets.set(KEY_NAME, new_key)
        try:
            for p, aad, data in items:
                self._write(p, self._seal(data, aad))
        except Exception:
            self.secrets.set(KEY_NAME, base64.b64encode(old_key).decode())
            raise
        return len(items)
