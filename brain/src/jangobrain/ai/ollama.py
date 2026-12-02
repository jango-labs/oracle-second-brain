from __future__ import annotations

import json
import time
from collections.abc import Iterator

import httpx

from ..config import AISettings
from .base import ChatResult, ProviderUnavailable

NOMIC_PREFIX = {"document": "search_document: ", "query": "search_query: "}


class OllamaProvider:
    name = "local"

    def __init__(self, cfg: AISettings, client: httpx.Client | None = None):
        self.cfg = cfg
        self.chat_model = cfg.chat_model
        self.embed_model = cfg.embed_model
        self.http = client or httpx.Client(base_url=cfg.base_url, timeout=cfg.request_timeout_seconds)

    # ---- plumbing ----
    def _post(self, path: str, body: dict) -> dict:
        try:
            r = self.http.post(path, json=body)
        except httpx.HTTPError as e:
            raise ProviderUnavailable(f"Ollama not reachable at {self.cfg.base_url}: {type(e).__name__}") from e
        if r.status_code == 404:
            raise ProviderUnavailable(f"model not installed: {r.text[:200]} (ollama pull <model>)")
        if r.status_code >= 400:
            raise ProviderUnavailable(f"Ollama error {r.status_code}: {r.text[:300]}")
        return r.json()

    def available(self) -> bool:
        try:
            tags = self.http.get("/api/tags", timeout=3).json()
            have = {m["name"] for m in tags.get("models", [])}
            return any(self.chat_model == n or self.chat_model + ":latest" == n for n in have) or self.chat_model in have
        except (httpx.HTTPError, ValueError):
            return False

    def info(self) -> dict:
        try:
            tags = self.http.get("/api/tags", timeout=3).json().get("models", [])
            ps = self.http.get("/api/ps", timeout=3).json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return {"provider": self.name, "reachable": False, "chat_model": self.chat_model, "embed_model": self.embed_model}
        digest = {m["name"]: m.get("digest") for m in tags}
        return {"provider": self.name, "reachable": True, "chat_model": self.chat_model, "embed_model": self.embed_model,
                "installed": sorted(digest),
                "chat_digest": digest.get(self.chat_model) or digest.get(self.chat_model + ":latest"),
                "embed_digest": digest.get(self.embed_model) or digest.get(self.embed_model + ":latest"),
                "loaded": [{"name": m["name"], "size_mb": round(m.get("size", 0) / 1e6), "vram_mb": round(m.get("size_vram", 0) / 1e6),
                            "expires_at": m.get("expires_at")} for m in ps]}

    # ---- chat ----
    def _body(self, messages, schema, temperature, max_tokens, think, stream) -> dict:
        opts = {"temperature": self.cfg.temperature if temperature is None else temperature, "num_ctx": self.cfg.num_ctx}
        if max_tokens:
            opts["num_predict"] = max_tokens
        body = {"model": self.chat_model, "messages": messages, "stream": stream, "options": opts,
                "keep_alive": self.cfg.keep_alive, "think": think}
        if schema:
            body["format"] = schema
        return body

    def chat(self, messages, *, schema=None, temperature=None, max_tokens=None, think=False) -> ChatResult:
        t0 = time.monotonic()
        d = self._post("/api/chat", self._body(messages, schema, temperature, max_tokens, think, False))
        return ChatResult(text=d.get("message", {}).get("content", ""), model=self.chat_model, seconds=time.monotonic() - t0,
                          prompt_tokens=d.get("prompt_eval_count", 0), output_tokens=d.get("eval_count", 0), raw=d)

    def chat_stream(self, messages, *, temperature=None, max_tokens=None) -> Iterator[str]:
        body = self._body(messages, None, temperature, max_tokens, False, True)
        try:
            with self.http.stream("POST", "/api/chat", json=body) as r:
                if r.status_code >= 400:
                    raise ProviderUnavailable(f"Ollama error {r.status_code}")
                for line in r.iter_lines():
                    if line:
                        d = json.loads(line)
                        if tok := d.get("message", {}).get("content"):
                            yield tok
        except httpx.HTTPError as e:
            raise ProviderUnavailable(f"Ollama not reachable: {type(e).__name__}") from e

    # ---- embeddings ----
    def embed(self, texts: list[str], kind: str = "document") -> list[list[float]]:
        if not texts:
            return []
        prefix = NOMIC_PREFIX.get(kind, "") if "nomic" in self.embed_model else ""
        out: list[list[float]] = []
        for i in range(0, len(texts), self.cfg.embed_batch_size):
            batch = [prefix + t for t in texts[i:i + self.cfg.embed_batch_size]]
            d = self._post("/api/embed", {"model": self.embed_model, "input": batch, "keep_alive": self.cfg.keep_alive,
                                          "truncate": True})
            out += d["embeddings"]
        return out

    def unload(self) -> None:
        for m in (self.chat_model, self.embed_model):
            try:
                self.http.post("/api/generate", json={"model": m, "keep_alive": 0}, timeout=10)
            except httpx.HTTPError:
                pass
