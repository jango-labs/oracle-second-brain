"""Structured AI tasks. Each task: prompt + JSON schema + validation + one repair retry. Inputs are bounded evidence, never the vault."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError

from .base import AIProvider, ProviderUnavailable

T = TypeVar("T", bound=BaseModel)

Domain = Literal["photography", "travel", "food", "technology", "learning", "home", "purchases", "events",
                 "people", "projects", "personal", "other"]
EntityType = Literal["person", "organization", "place", "trip", "project", "event", "decision", "preference", "idea", "product", "restaurant",
                     "recipe", "photography_location", "photography_technique", "equipment", "topic"]
Basis = Literal["stated", "inferred", "observed", "uncertain"]


class Classification(BaseModel):
    doc_kind: str = Field(description="e.g. article, booking confirmation, note, manual, receipt, recipe, meeting notes")
    primary_domain: Domain
    secondary_domains: list[Domain] = []
    confidence: float = Field(ge=0, le=1)


class EntityMention(BaseModel):
    name: str
    type: EntityType
    aliases: list[str] = []
    segment_ids: list[str] = []


class Entities(BaseModel):
    entities: list[EntityMention]


class ExtractedFact(BaseModel):
    entity: str = Field(description="name of the entity this fact is about, exactly as listed")
    statement: str = Field(description="one self-contained, factual sentence")
    basis: Basis = Field(description="stated = explicit in the text; inferred = reasoned; observed = shown by data; uncertain = hedged/planned/mentioned only")
    segment_id: str
    effective_date: str | None = Field(None, description="ISO date if the text gives one")


class Facts(BaseModel):
    facts: list[ExtractedFact]


class ExtractedRelationship(BaseModel):
    subject: str
    predicate: str = Field(description="short verb phrase, e.g. uses, located_in, part_of, attended, decided_in")
    object: str
    segment_id: str
    basis: Basis


class Relationships(BaseModel):
    relationships: list[ExtractedRelationship]


class Summary(BaseModel):
    title: str
    summary: str = Field(description="at most 60 words")
    key_points: list[str]


class Metadata(BaseModel):
    title: str
    tags: list[str]
    summary: str
    language: str
    dates_mentioned: list[str] = []


class TripSegment(BaseModel):
    kind: Literal["flight", "hotel", "car", "train", "activity", "other"]
    summary: str = Field(description="one factual sentence with provider, dates/times, places and the booking/confirmation reference if given")
    segment_id: str


class TripExtraction(BaseModel):
    is_booking: bool = Field(description="true only if the text is a real booking/reservation/itinerary confirmation (not a promotion or a question)")
    destination: str = Field(description="the place being travelled TO (the far end of a round trip: e.g. Nairobi or Kilimanjaro, Lisbon), NEVER the home/departure airport city the trip starts and ends in; empty if unknown")
    start_date: str | None = Field(None, description="ISO date of the first day of travel/stay")
    end_date: str | None = Field(None, description="ISO date of the last day")
    segments: list[TripSegment] = []


class WarrantyExtraction(BaseModel):
    is_warranty: bool = Field(description="true only if the text is a real warranty, protection plan, service contract or coverage notice for a product the user owns")
    product: str = Field("", description="the product or item covered")
    provider: str = Field("", description="company providing or administering the coverage")
    plan: str = Field("", description="plan name or coverage type, e.g. 2-year protection plan")
    start_date: str | None = Field(None, description="ISO date coverage starts (purchase or effective date)")
    end_date: str | None = Field(None, description="ISO date coverage ends/expires; null if not stated")
    segment_id: str = Field("", description="id of the segment that states the dates or coverage")


class Answer(BaseModel):
    answer: str
    citations: list[str] = Field(description="evidence ids (E1, E2...) that support the answer")
    insufficient_evidence: bool = Field(description="true if the evidence does not answer the question")


class Consolidation(BaseModel):
    relation: Literal["duplicate", "update", "supersede", "context_specific", "conflict", "unrelated"]
    reason: str


SYSTEM = ("You are the extraction engine of a private personal knowledge system. Use ONLY the supplied text. Never invent facts. "
          "Facts: basis=stated when the text itself asserts it (including instructions, recommendations and advice given by the source); "
          "basis=inferred when you had to reason beyond the text; basis=uncertain ONLY when the text hedges, plans or merely mentions a "
          "possibility (might, may, planning to, considering) - a plan or mention is not proof that something happened. "
          "Reply with JSON matching the schema.")


@dataclass
class TaskMeta:
    attempts: int
    valid_first_try: bool
    seconds: float
    output_tokens: int
    prompt_tokens: int
    error: str | None = None


def render_segments(segments, limit_chars: int = 6000) -> str:
    out, n = [], 0
    for s in segments:
        line = f"[{s.id}] ({s.locator}) {s.text}"
        n += len(line)
        if n > limit_chars:
            break
        out.append(line)
    return "\n".join(out)


def _repair(text: str) -> str | None:
    """Salvage truncated / slightly broken JSON from a small local model: cut back to the last complete element and close the open brackets."""
    stack, in_str, esc, cuts = [], False, False, []
    for i, ch in enumerate(text):
        if in_str:
            esc = (ch == "\\" and not esc)
            if ch == '"' and not esc:
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
        elif ch == "," and stack and text[:i].rstrip()[-1:] in "}]":      # only between complete elements, never inside one
            cuts.append((i, "".join(reversed(stack))))
    for i, closers in reversed(cuts[-60:]):
        try:
            json.loads(text[:i] + closers)
            return text[:i] + closers
        except ValueError:
            continue
    return None


def _loads(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        fixed = _repair(text)
        if fixed is None:
            raise
        return json.loads(fixed)


def run_task(provider: AIProvider, model: type[T], instruction: str, content: str, *, retries: int = 1,
             max_tokens: int = 1500) -> tuple[T | None, TaskMeta]:
    """Run one structured task. Returns (parsed or None, meta). Raises ProviderUnavailable only if the provider is down."""
    schema = model.model_json_schema()
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"{instruction}\n\n{content}"}]
    meta = TaskMeta(0, False, 0.0, 0, 0)
    last_err = None
    for attempt in range(retries + 1):
        meta.attempts = attempt + 1
        t0 = time.monotonic()
        try:
            res = provider.chat(messages, schema=schema, max_tokens=max_tokens, think=False)
        except ProviderUnavailable:
            raise
        meta.seconds += time.monotonic() - t0
        meta.output_tokens += res.output_tokens
        meta.prompt_tokens += res.prompt_tokens
        try:
            obj = model.model_validate(_loads(res.text))
            meta.valid_first_try = attempt == 0
            return obj, meta
        except (ValueError, ValidationError, json.JSONDecodeError) as e:
            last_err = f"{type(e).__name__}: {str(e)[:300]}"
            messages = messages + [{"role": "assistant", "content": res.text},
                                   {"role": "user", "content": f"That was invalid ({last_err}). Return only valid JSON matching the schema."}]
    meta.error = last_err
    return None, meta


# ---------------- tasks ----------------
def classify(p: AIProvider, title: str, segments):
    return run_task(p, Classification, "Classify this document.", f"Title: {title}\n\n{render_segments(segments)}")


def extract_entities(p: AIProvider, title: str, segments):
    return run_task(p, Entities, "List the distinct entities this text is substantially about (not passing mentions), with the best type: "
                                 "person (named individuals), organization (companies, brands, banks, airlines, hotel groups, agencies), place, project, photography_technique, photography_location, equipment (cameras, lenses, "
                                 "gear), product (things bought), event, decision (a choice that was made), preference, recipe, restaurant, idea, and "
                                 "topic for everything else - concepts, subjects, species, animals and activities (e.g. herons, panning). Do not list the "
                                 "document itself. Cite segment ids.",
                    f"Title: {title}\n\n{render_segments(segments)}")


def extract_facts(p: AIProvider, title: str, entity_names: list[str], segments):
    return run_task(p, Facts, "Extract durable facts about these entities. Each fact must cite the segment id it came from and be "
                              "supported by that segment. Skip trivia.",
                    f"Entities: {json.dumps(entity_names)}\nTitle: {title}\n\n{render_segments(segments)}", max_tokens=2000)


def extract_relationships(p: AIProvider, title: str, entity_names: list[str], segments):
    return run_task(p, Relationships, "List relationships between the listed entities that the text states or clearly implies.",
                    f"Entities: {json.dumps(entity_names)}\nTitle: {title}\n\n{render_segments(segments)}")


def summarize(p: AIProvider, title: str, segments):
    return run_task(p, Summary, "Summarize this document.", f"Title: {title}\n\n{render_segments(segments)}")


def generate_metadata(p: AIProvider, title: str, segments):
    return run_task(p, Metadata, "Generate metadata for this document: a clean title, 3-6 lowercase tags, a one-sentence summary, the language, and any dates mentioned.",
                    f"Title: {title}\n\n{render_segments(segments, 3000)}")


def judge_consolidation(p: AIProvider, entity: str, existing: str, new: str, existing_date: str | None = None, new_date: str | None = None):
    instr = ("Decide how a NEW statement relates to an EXISTING one about the same entity. duplicate=same meaning; update=adds detail, "
             "compatible; supersede=replaces the old one because things changed over time; context_specific=both true in different "
             "contexts; conflict=cannot both be true and no time explains it; unrelated=different topic.")
    return run_task(p, Consolidation, instr, f"Entity: {entity}\nEXISTING ({existing_date or 'undated'}): {existing}\nNEW ({new_date or 'undated'}): {new}",
                    max_tokens=300)


def answer_question(p: AIProvider, question: str, evidence: list[tuple[str, str]]):
    ev = "\n".join(f"[{i}] {t}" for i, t in evidence)
    return run_task(p, Answer, "Answer the question using only the numbered evidence. Be concise. Cite evidence ids. If the evidence "
                               "does not contain the answer, set insufficient_evidence=true and say you could not find it.",
                    f"Question: {question}\n\nEvidence:\n{ev}", max_tokens=600)


def extract_trip(p: AIProvider, title: str, segments):
    return run_task(p, TripExtraction, "If this is a travel booking, reservation or itinerary confirmation, extract the trip: destination city, overall start and end "
                                       "dates (ISO), and each flight / hotel / car / train segment as ONE factual sentence citing its segment id. "
                                       "Use only what the text states. If it is not a real confirmation, set is_booking=false.",
                    f"Title: {title}\n\n{render_segments(segments)}", max_tokens=1200)


def extract_warranty(p: AIProvider, title: str, segments):
    return run_task(p, WarrantyExtraction, "If this is a warranty, extended protection plan, service contract or coverage document, extract the covered product, provider, "
                                           "plan, and start/end dates (ISO). Only state an end_date if the text gives it or a term that, with the start date, gives it explicitly. "
                                           "Otherwise set it to null. If it is not a real coverage document, set is_warranty=false.",
                    f"Title: {title}\n\n{render_segments(segments)}", max_tokens=600)
