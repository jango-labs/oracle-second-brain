"""Confidence gate and autonomy policy (section 13/14 of the specification). Pure functions, easy to audit and test."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..knowledge.models import Confidence

# object types where a *new object* is never created automatically (consequential or identity-bearing)
REVIEW_FIRST_CREATE = {"person", "preference", "decision", "project", "trip", "event", "purchase", "home_asset", "journal_entry"}
# object types whose existing facts are never superseded without approval
PROTECTED_FROM_SUPERSEDE = {"preference", "decision", "project", "person"}
BASIS_SCORE = {"stated": 0.9, "observed": 0.85, "inferred": 0.6, "uncertain": 0.3}
BASIS_CONFIDENCE = {"stated": Confidence.OBSERVED, "observed": Confidence.OBSERVED, "inferred": Confidence.INFERRED,
                    "uncertain": Confidence.UNCERTAIN}


@dataclass
class Gate:
    action: str          # auto | review | drop
    reason: str


def score(basis: str, user_authored: bool) -> float:
    base = BASIS_SCORE.get(basis, 0.3)
    return min(1.0, base + 0.08) if user_authored and basis == "stated" else base


def confidence_for(basis: str, user_authored: bool) -> Confidence:
    if user_authored and basis == "stated":
        return Confidence.EXPLICIT
    return BASIS_CONFIDENCE.get(basis, Confidence.UNCERTAIN)


def gate_new_fact(sc: float, threshold: float, basis: str) -> Gate:
    if basis == "uncertain":
        return Gate("drop", "hedged/planned/mentioned only: not recorded as fact")
    if sc < threshold:
        return Gate("review", "below the auto-write confidence threshold")
    return Gate("auto", "high confidence, non-conflicting")


def gate_new_entity(type_: str, has_confident_fact: bool) -> Gate:
    if type_ in REVIEW_FIRST_CREATE:
        return Gate("review", f"creating a {type_.replace('_', ' ')} note needs approval")
    if not has_confident_fact:
        return Gate("review", "no high-confidence fact to justify a new note")
    return Gate("auto", "safe new note")


def gate_supersession(obj_type: str, old_origin: str, sc: float, threshold: float, has_date: bool) -> Gate:
    if obj_type in PROTECTED_FROM_SUPERSEDE:
        return Gate("review", f"changing established {obj_type} knowledge needs approval")
    if old_origin == "user_stated":
        return Gate("review", "would replace something the user stated directly")
    if sc < threshold or not has_date:
        return Gate("review", "supersession is not dated and high-confidence")
    return Gate("auto", "dated, high-confidence update of AI-extracted knowledge")


HEDGE = re.compile(r"\b(might|may|maybe|perhaps|possibly|probably|could|considering|thinking (?:of|about)|planning (?:to|on)|plan(?:s)? to|"
                   r"hope(?:s)? to|wants? to|would like to|not sure|unsure|if (?:the|we|i|he|she|they)|should i|tentative(?:ly)?|"
                   r"supposed to|going to try|might be|are (?:planning|considering)|will probably)\b"
                   r"|\b(?:i|we)\s+(?:should|need to|must|have to|will|shall|am going to|are going to|ought to)\b", re.I)   # first-person intentions are to-dos, not facts
_WORD = re.compile(r"[a-z0-9]+")


def best_sentence(statement: str, segment_text: str) -> str:
    """The sentence of the cited segment that best overlaps the extracted statement."""
    target = set(_WORD.findall(statement.lower()))
    best, best_j = segment_text, -1.0
    for sent in re.split(r"(?<=[.!?])\s+|\n+", segment_text):
        w = set(_WORD.findall(sent.lower()))
        if not w:
            continue
        j = len(w & target) / len(w | target)
        if j > best_j:
            best, best_j = sent, j
    return best


def calibrate_basis(basis: str, statement: str, segment_text: str) -> str:
    """Deterministic guard for the most safety-relevant label: is the cited sentence hedged/planned (so NOT a fact), or asserted?
    Models are unreliable at this on advice-style text, so the lexicon decides between stated and uncertain."""
    sentence = best_sentence(statement, segment_text)
    if HEDGE.search(sentence):
        return "uncertain"
    if basis == "uncertain":
        return "stated"            # asserted without hedging in the source text
    return basis


# Documents from other people (receipts, quotes, warranties, newsletters) must not spawn projects, decisions, preferences, journal entries,
# events or trips about YOU. Those only come from your own notes, or (trips) from the dedicated booking extractor.
THIRD_PARTY_SKIP_TYPES = {"project", "decision", "preference", "journal_entry", "event", "trip"}
_EMAIL = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
_DATEISH = re.compile(r"(?i)^(?:(?:mon|tues?|wednes|thurs?|fri|satur|sun)day,?\s+)?(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?|\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?|\d{4}-\d{2}-\d{2})$")


_GENERIC_WORDS = {"airline", "airlines", "airport", "hotel", "hotels", "resort", "flight", "flights", "company", "companies", "inc", "llc", "corp", "corporation",
                  "ltd", "bank", "insurance", "store", "shop", "agency", "restaurant", "vendor", "customer", "airways", "air"}


def junk_entity_name(name: str) -> bool:
    """Names that are not entities at all: email addresses, dates, bare numbers/ids, and bare generic words ("airlines", "hotel")."""
    n = name.strip()
    if n.lower().rstrip(".") in _GENERIC_WORDS:
        return True
    return bool(_EMAIL.match(n) or _DATEISH.match(n) or re.fullmatch(r"[#\d\s/.-]+", n) or re.fullmatch(r"(?i)(order|invoice|estimate|ref|reference|confirmation)\s*#?\s*[\w-]*\d[\w-]*", n))
