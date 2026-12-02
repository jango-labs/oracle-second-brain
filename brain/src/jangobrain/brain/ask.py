"""Ask: retrieve evidence, answer concisely from it, never fabricate. Used identically by Jango AI and the MCP adapter."""
from __future__ import annotations

import re
from collections.abc import Iterator

from ..ai.base import AIProvider, ProviderUnavailable
from ..search.retrieve import EvidenceItem, Query, RetrievalResult, Retriever

WENT_RE = re.compile(r"\b(did i (go|visit|travel|attend|stay|fly)|when did i (go|visit|travel|attend|stay|fly)|was i (in|at|there)|have i been)\b", re.I)
NEXT_RE = re.compile(r"\b(next|upcoming|soonest|coming up|later this|still (to|have to)|will i)\b", re.I)
AUDIO_RE = re.compile(r"(?i)\b(audio|hi-?fi|stereo|turntables?|record players?|vinyl|cassettes?|cd players?|cd changers?|speakers?|amplifiers?|amps?|preamp\w*|receivers?|tuners?|mcintosh|bowers|b&w|rotel|marantz|pro-?ject|eversolo|two-channel|manuals?)\b")
NOT_CONFIRMED = ("Note: these records are bookings and plans. Your Second Brain has nothing confirming that the trip actually took place - "
                 "confirm it on the Today page (\"Did you take this trip?\") and I will remember it.")
NOT_FOUND = "I couldn't find that in your Second Brain or the sources searched."
SYSTEM = ("You are The Oracle, the user's private assistant answering from their personal Second Brain. Use ONLY the numbered evidence. "
          "Be concise (1-3 sentences unless asked for more). Cite evidence ids like [E1]. State each point ONCE: if several evidence items say "
          "the same thing, give one sentence and cite them together like [E1, E3]; never restate the same fact. If a fact is marked SUPERSEDED, say it "
          "is no longer current and give the current one. Distinguish what the user explicitly stated from inferred information. "
          "A reservation, booking, ticket or plan proves only that something was arranged, NOT that it happened: for 'did I go / when did I' questions "
          "report the booked dates, say whether those dates are in the past or future relative to today's date, and say plainly that the Brain has no record "
          "confirming it actually took place unless the evidence says completed/attended. Use correct tense: past dates are not 'scheduled'. "
          "For 'next / upcoming' questions consider ONLY items dated today or later; anything dated earlier than today's date is in the past and must not be offered "
          "as upcoming (if the only matching items are in the past, say there is nothing upcoming and that the most recent one already took place). "
          "Equipment listed as PLANNED / considering is NOT owned: never say the user has it, and say 'planned' for it; never invent prices, dates or connections. "
          "A record or disc is linked to a playback device only logically (not loaded in it). "
          "Answer the EXACT question asked: never say yes unless the evidence states it. If the evidence shows a different status than the one "
          "asked about (for example planned vs booked, considered vs decided, mentioned vs happened), say so plainly. "
          f"If the evidence does not answer the question, reply exactly: {NOT_FOUND}")
RANK = {"CONFIRMED": 5, "EXPLICIT": 4, "OBSERVED": 3, "INFERRED": 2, "UNCERTAIN": 1, "CONFLICTING": 1}


def format_evidence(ev: list[EvidenceItem], via: str | None = None) -> str:
    lines = []
    for e in ev:
        meta = " ".join(x for x in (e.state, e.confidence, f"{e.effective_from or ''}→{e.effective_to or ''}" if e.effective_from or e.effective_to else "") if x)
        src = "; ".join(f"{s.title or s.source_id}{(', ' + s.locator) if s.locator else ''}" for s in e.sources[:3])
        lines.append(f"[{e.id}] {e.text}" + (f"  ({meta})" if meta else "") + (f"  [source: {src}]" if src else "")
                     + (f"  [extracted from the same document as the facts about {via}: so it came from {via}]" if via and e.signals.get("co_source") else ""))
    return "\n".join(lines)


def summarize_confidence(ev: list[EvidenceItem], cited: list[str]) -> dict:
    used = [e for e in ev if e.id in cited] or ev[:1]
    if not used:
        return {"level": "none", "basis": []}
    worst = min(used, key=lambda e: RANK.get(e.confidence or "", 3))
    levels = {e.confidence for e in used if e.confidence}
    label = "high" if levels and levels <= {"CONFIRMED", "EXPLICIT"} else "medium" if levels <= {"CONFIRMED", "EXPLICIT", "OBSERVED"} else "low"
    superseded = [e.id for e in used if e.state == "SUPERSEDED"]
    return {"level": label, "weakest": worst.confidence, "basis": sorted(levels), "includes_superseded": superseded,
            "sources": len({s.source_id for e in used for s in e.sources})}


def _cited(text: str, ev: list[EvidenceItem]) -> list[str]:
    """Citation ids in [E1], [E1, E3] or [E1][E2] form, in order of first use, restricted to evidence that actually exists."""
    ids = {e.id for e in ev}
    found: list[str] = []
    for group in re.findall(r"\[(E\d+(?:\s*[,;]\s*E\d+)*)\]", text):
        found += re.findall(r"E\d+", group)
    return [i for i in dict.fromkeys(found) if i in ids]


class Asker:
    def __init__(self, retriever: Retriever, provider: AIProvider | None, live_search=None, upcoming=None, image_for=None, audio=None, audio_answer=None):
        self.retriever, self.provider, self.live_search, self.upcoming, self.image_for, self.audio, self.audio_answer = retriever, provider, live_search, upcoming, image_for, audio, audio_answer

    def gather(self, question: str, scopes: list[str], k: int = 8, extra_evidence: list[EvidenceItem] | None = None, **filters) -> RetrievalResult:
        res = self.retriever.retrieve(Query(question, scopes=scopes, k=k, **filters))
        # A knowledge fact and the source page it was extracted from are the same information: keep the fact (precise, dated, with
        # confidence) and drop the raw page chunk when it comes from a place the fact already cites.
        cited = {(src.source_id, src.locator) for e in res.evidence if e.kind == "fact" for src in e.sources}
        # ...but only when the page chunk is short enough for the fact to stand for it: a long chunk (a whole email body, an order's line
        # items) holds details the one-line fact does not, and its locator ("email body") is too coarse to prove otherwise.
        res.evidence = [e for e in res.evidence if not (e.kind == "source" and len(e.text) <= 500 and any((x.source_id, x.locator) in cited for x in e.sources))]
        for i, e in enumerate(res.evidence, 1):
            e.id = f"E{i}"
            if self.image_for and e.object_id:
                e.image = self.image_for(e.object_id)
        for i, e in enumerate(extra_evidence or [], len(res.evidence) + 1):
            e.id = f"E{i}"
            res.evidence.append(e)
        if self.upcoming and NEXT_RE.search(question):     # the Brain's own dated records, filtered by code to today-or-later (the model must not do date maths)
            text, past = self.upcoming()
            # already-finished trips/events are not candidates for "next"; neither are raw source pages (mostly old confirmations): the
            # Upcoming list below carries the current facts of every future trip/event
            res.evidence = [e for e in res.evidence if e.object_id not in past and not (e.kind == "source" and e.scope == "brain")]
            for i, e in enumerate(res.evidence, 1):
                e.id = f"E{i}"
            if text:
                res.evidence.append(EvidenceItem(id=f"E{len(res.evidence) + 1}", kind="context", title="Upcoming (today or later)", text=text, signals={"upcoming": True}))
        if self.audio and AUDIO_RE.search(question):          # the inventory is assembled by code so owned vs planned can never be mixed up
            text = self.audio()
            if text:
                res.evidence.append(EvidenceItem(id=f"E{len(res.evidence) + 1}", kind="context", title="Audio equipment inventory", text=text, signals={"audio_inventory": True}))
        if self.live_search:                      # live connectors (email/photos): evidence, never copied into the vault
            extra = self.live_search(question, scopes)
            for i, e in enumerate(extra, len(res.evidence) + 1):
                e.id = f"E{i}"
                res.evidence.append(e)
        return res

    def ask_stream(self, question: str, scopes: list[str] | None = None, history: list[dict] | None = None,
                   extra_evidence: list[EvidenceItem] | None = None, **filters) -> Iterator[dict]:
        scopes = scopes or ["brain"]
        res = self.gather(question, scopes, extra_evidence=extra_evidence, **filters)
        yield {"type": "evidence", "evidence": [e.model_dump() for e in res.evidence], "mode": res.mode, "entities": res.entities,
               "diagnostics": res.diagnostics}
        if not res.evidence:
            yield {"type": "token", "text": NOT_FOUND}
            yield {"type": "done", "answer": NOT_FOUND, "citations": [], "confidence": summarize_confidence([], []), "found": False}
            return
        exact = self.audio_answer(question) if (self.audio_answer and AUDIO_RE.search(question)) else None
        if exact:                                   # a plain inventory question: the answer is the inventory itself, composed by code
            inv = next((e for e in res.evidence if e.title == "Audio equipment inventory"), None)
            cite = f" [{inv.id}]" if inv else ""
            yield {"type": "token", "text": exact + cite}
            yield {"type": "done", "answer": exact + cite, "citations": [inv.id] if inv else [], "confidence": summarize_confidence(res.evidence, [inv.id] if inv else []), "found": True}
            return
        if self.provider is None:
            yield {"type": "error", "message": "no AI provider configured"}
            return
        msgs = [{"role": "system", "content": SYSTEM}]
        for h in (history or [])[-6:]:
            msgs.append({"role": h["role"], "content": h["content"]})
        from datetime import date as _date

        via = next((e["title"] for e in res.entities if e.get("type") in ("organization", "person", "place")), None)
        msgs.append({"role": "user", "content": f"Today's date: {_date.today():%A, %B %d, %Y}\n\nQuestion: {question}\n\nEvidence:\n{format_evidence(res.evidence, via)}"})
        text = ""
        try:
            for tok in self.provider.chat_stream(msgs, max_tokens=500):
                text += tok
                yield {"type": "token", "text": tok}
        except ProviderUnavailable as e:
            yield {"type": "error", "message": f"The local model is unavailable ({str(e)[:100]}). Evidence is shown above."}
            return
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        found = NOT_FOUND not in text
        if found and WENT_RE.search(question) and not any(re.search(r"(?i)trip_status: (completed|underway)", e.text) for e in res.evidence if e.kind != "context"):
            yield {"type": "token", "text": "\n\n" + NOT_CONFIRMED}      # a booking is not proof it happened: stated by code, not left to the model
            text += "\n\n" + NOT_CONFIRMED
        cited = _cited(text, res.evidence) if found else []
        yield {"type": "done", "answer": text, "citations": cited, "confidence": summarize_confidence(res.evidence, cited), "found": found}

    def ask(self, question: str, scopes: list[str] | None = None, **kw) -> dict:
        out: dict = {"evidence": []}
        for ev in self.ask_stream(question, scopes, **kw):
            if ev["type"] == "evidence":
                out["evidence"], out["mode"] = ev["evidence"], ev["mode"]
            elif ev["type"] == "done":
                out.update({k: ev[k] for k in ("answer", "citations", "confidence", "found")})
            elif ev["type"] == "error":
                out.update({"error": ev["message"], "answer": None, "found": bool(out["evidence"])})
        return out
