from __future__ import annotations

from ..config import Settings
from .base import AIProvider, ProviderUnavailable


_OVERRIDE: AIProvider | None = None


def set_provider_override(p: AIProvider | None) -> None:
    """Tests (and embedding apps) can pin a provider instance."""
    global _OVERRIDE
    _OVERRIDE = p


def get_provider(settings: Settings) -> AIProvider:
    """Factory. Cloud/other providers are deliberately unimplemented and require ai.allow_external."""
    if _OVERRIDE is not None:
        return _OVERRIDE
    kind = settings.ai.provider
    if kind == "local":
        from .ollama import OllamaProvider

        return OllamaProvider(settings.ai)
    if kind == "fake":
        from .fake import FakeProvider

        return FakeProvider()
    if kind in ("claude_desktop_mcp", "future_claude_api", "future_other"):
        raise ProviderUnavailable(
            f"provider '{kind}' is a reserved extension point and is not implemented. Claude Desktop reaches the Brain "
            f"through the MCP adapter (it is not a backend); external APIs stay off (ai.allow_external={settings.ai.allow_external}).")
    raise ProviderUnavailable(f"unknown ai.provider {kind!r}")
