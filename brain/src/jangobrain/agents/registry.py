"""Agent profiles: data, not code. One shared Brain; an agent is a role + scoped tools + domains + boundaries (no private memory)."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

from ..config import Settings

PROFILE_DIR = Path(__file__).parent / "profiles"
KNOWN_TOOLS = {"search_brain", "get_entity", "get_project", "get_timeline", "get_relationships", "calendar_read", "search_email", "search_photos", "read_source"}


class AgentProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    role: str
    keywords: list[str]
    tools: list[str]
    knowledge_domains: list[str]
    scopes: list[str] = ["brain"]
    protected_categories: list[str] = []
    action_boundaries: list[str]
    escalation: list[str]
    proposes: bool = False
    example_workflows: list[str] = []

    def model_post_init(self, _c) -> None:
        bad = set(self.tools) - KNOWN_TOOLS
        if bad:
            raise ValueError(f"{self.id}: unknown tools {sorted(bad)}")


def install_defaults(settings: Settings) -> list[str]:
    d = settings.config_dir / "agents"
    d.mkdir(parents=True, exist_ok=True)
    added = []
    for f in PROFILE_DIR.glob("*.yaml"):
        if not (d / f.name).exists():          # never overwrite the user's edits
            shutil.copy(f, d / f.name)
            added.append(f.name)
    return added


def load_profiles(settings: Settings | None = None) -> dict[str, AgentProfile]:
    d = (settings.config_dir / "agents") if settings is not None and (settings.config_dir / "agents").is_dir() else PROFILE_DIR
    return {p.id: p for p in (AgentProfile.model_validate(yaml.safe_load(f.read_text())) for f in sorted(d.glob("*.yaml")))}


def route(question: str, profiles: dict[str, AgentProfile], min_score: int = 1) -> tuple[str | None, dict[str, int]]:
    """Cheap, explainable routing: keyword hits per agent. Ties/low scores fall back to the general Jango AI front door (None)."""
    q = question.lower()
    scores = {pid: sum(1 for k in p.keywords if re.search(r"\b" + re.escape(k) + r"\b", q)) for pid, p in profiles.items()}
    best = max(scores.values(), default=0)
    winners = [p for p, s in scores.items() if s == best]
    if best < min_score or len(winners) != 1:
        return None, scores
    return winners[0], scores
