from __future__ import annotations

import json
import re
from collections.abc import Iterator

from pydantic import BaseModel

from .. import review
from ..ai import tasks as T
from ..brain.ask import NOT_FOUND, SYSTEM as BASE_SYSTEM, Asker, format_evidence, summarize_confidence, _cited
from ..brain.service import BrainService
from ..search.retrieve import Query
from .registry import AgentProfile

ACTION_VERBS = re.compile(r"\b(schedule|plan|remind|add to|put on|book|set up|block|create a|make a list|grocery|packing list|chore)\b", re.I)


class ProposedAction(BaseModel):
    type: str          # time_block | reminder | task | grocery_list | itinerary_change | chore | note
    title: str
    details: str


class ProposalSet(BaseModel):
    proposals: list[ProposedAction]


class AgentRunner:
    def __init__(self, brain: BrainService):
        self.brain = brain

    def system_prompt(self, p: AgentProfile) -> str:
        return (BASE_SYSTEM + f"\n\nYou are acting as: {p.name}.\n{p.role}\nBoundaries:\n- " + "\n- ".join(p.action_boundaries) +
                "\nWhen the user asks for an action, describe what you would propose; never claim to have done it.")

    def ask_stream(self, profile: AgentProfile, question: str, scopes: list[str] | None = None, history=None,
                   extra_evidence=None, allow_protected: list[str] | None = None) -> Iterator[dict]:
        allowed = [s for s in (scopes or profile.scopes) if s in profile.scopes or s == "everything" and False] or profile.scopes[:1]
        res = self.brain.retriever.retrieve(Query(question, scopes=allowed, k=8, object_types=None))
        # restrict to the agent's knowledge domains (sources and context chunks remain visible: they carry the documents)
        res.evidence = [e for e in res.evidence if e.kind in ("source", "context") or e.object_type in (set(profile.knowledge_domains) | {"source", "topic"})
                        or e.kind in ("email", "calendar", "photo")][:8]
        for i, e in enumerate(res.evidence, 1):
            e.id = f"E{i}"
        live_notes: list[str] = []
        if self.brain.connectors and (set(allowed) & {"email", "photos"} or "calendar_read" in profile.tools):
            tool_scopes = [s for s in allowed if s in ("email", "photos")]
            if "calendar_read" in profile.tools and "brain" in allowed:
                tool_scopes.append("calendar")
            if "search_email" not in profile.tools:
                tool_scopes = [s for s in tool_scopes if s != "email"]
            if "search_photos" not in profile.tools:
                tool_scopes = [s for s in tool_scopes if s != "photos"]
            if tool_scopes:
                for e in self.brain.connectors.live_search(question, tool_scopes, live_notes):
                    e.id = f"E{len(res.evidence) + 1}"
                    res.evidence.append(e)
        for e in extra_evidence or []:
            e.id = f"E{len(res.evidence) + 1}"
            res.evidence.append(e)
        yield {"type": "evidence", "evidence": [e.model_dump() for e in res.evidence], "mode": res.mode, "entities": res.entities,
               "diagnostics": res.diagnostics, "agent": profile.id, "notes": live_notes}
        if not res.evidence:
            yield {"type": "token", "text": NOT_FOUND}
            yield {"type": "done", "answer": NOT_FOUND, "citations": [], "confidence": summarize_confidence([], []), "found": False, "agent": profile.id, "proposals": []}
            return
        msgs = [{"role": "system", "content": self.system_prompt(profile)}]
        msgs += [{"role": h["role"], "content": h["content"]} for h in (history or [])[-6:]]
        from datetime import date as _date

        msgs.append({"role": "user", "content": f"Today's date: {_date.today():%A, %B %d, %Y}\n\nQuestion: {question}\n\nEvidence:\n{format_evidence(res.evidence)}"})
        text = ""
        for tok in self.brain.provider.chat_stream(msgs, max_tokens=600):
            text += tok
            yield {"type": "token", "text": tok}
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        found = NOT_FOUND not in text
        cited = _cited(text, res.evidence) if found else []
        proposals = []
        if profile.proposes and found and ACTION_VERBS.search(question):
            obj, _ = T.run_task(self.brain.provider, ProposalSet,
                                f"As {profile.name}, list concrete actions you PROPOSE for the user (not done). Types: time_block, reminder, task, "
                                "grocery_list, itinerary_change, chore, note. Only propose what the evidence supports.",
                                f"Question: {question}\nAnswer given: {text}")
            if obj:
                for a in obj.proposals[:5]:
                    rid = review.create_item(self.brain.conn, "agent_action", f"[{profile.name}] {a.title}", a.details, payload={"agent": profile.id, **a.model_dump()},
                                             dedupe=True)
                    proposals.append({"review_id": rid, **a.model_dump()})
        yield {"type": "done", "answer": text, "citations": cited, "confidence": summarize_confidence(res.evidence, cited), "found": found,
               "agent": profile.id, "proposals": proposals}
