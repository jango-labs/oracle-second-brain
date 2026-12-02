"""Deterministic provider for tests: hashed bag-of-words embeddings and scripted chat answers. Never used in production."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Iterator

from .base import ChatResult

DIM = 2048


def _tokens(t: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", t.lower())


def embed_text(t: str) -> list[float]:
    v = [0.0] * DIM
    for tok in _tokens(t):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        v[h % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class FakeProvider:
    name = "fake"

    def __init__(self, responder: Callable[[list[dict], dict | None], str] | None = None, chat_model: str = "fake-chat",
                 embed_model: str = "fake-embed"):
        self.responder = responder
        self.chat_model, self.embed_model = chat_model, embed_model
        self.calls: list[dict] = []
        self.up = True

    def available(self) -> bool:
        return self.up

    def chat(self, messages, *, schema=None, temperature=None, max_tokens=None, think=False) -> ChatResult:
        self.calls.append({"messages": messages, "schema": schema})
        if not self.up:
            from .base import ProviderUnavailable
            raise ProviderUnavailable("fake provider is down")
        text = self.responder(messages, schema) if self.responder else json.dumps({})
        return ChatResult(text=text, model=self.chat_model, seconds=0.01, prompt_tokens=10, output_tokens=5)

    def chat_stream(self, messages, *, temperature=None, max_tokens=None) -> Iterator[str]:
        text = self.chat(messages).text
        for w in re.findall(r"\S+\s*", text):
            yield w

    def embed(self, texts, kind="document"):
        if not self.up:
            from .base import ProviderUnavailable
            raise ProviderUnavailable("fake provider is down")
        return [embed_text(t) for t in texts]

    def info(self) -> dict:
        return {"provider": "fake", "reachable": self.up, "chat_model": self.chat_model, "embed_model": self.embed_model,
                "chat_digest": "fake", "embed_digest": "fake", "loaded": []}

    def unload(self) -> None:
        pass
