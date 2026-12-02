"""AI provider abstraction. Business logic depends only on this interface, never on a specific model or vendor."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Protocol


class ProviderUnavailable(RuntimeError):
    """The provider cannot serve requests right now (service down, model missing, provider disabled)."""


@dataclass
class ChatResult:
    text: str
    model: str
    seconds: float = 0.0
    prompt_tokens: int = 0
    output_tokens: int = 0
    raw: dict = field(default_factory=dict)

    @property
    def tokens_per_second(self) -> float:
        return self.output_tokens / self.seconds if self.seconds and self.output_tokens else 0.0


class AIProvider(Protocol):
    name: str
    chat_model: str
    embed_model: str

    def available(self) -> bool: ...
    def chat(self, messages: list[dict], *, schema: dict | None = None, temperature: float | None = None,
             max_tokens: int | None = None, think: bool = False) -> ChatResult: ...
    def chat_stream(self, messages: list[dict], *, temperature: float | None = None,
                    max_tokens: int | None = None) -> Iterator[str]: ...
    def embed(self, texts: list[str], kind: str = "document") -> list[list[float]]: ...
    def info(self) -> dict: ...
    def unload(self) -> None: ...
