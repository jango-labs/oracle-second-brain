"""Entity resolution. Conservative: ambiguity goes to review; people are never merged on a partial match."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from ..knowledge.models import KnowledgeObject

COMPATIBLE = {frozenset({"topic", "photography_technique"}), frozenset({"topic", "idea"}), frozenset({"place", "photography_location"}),
              frozenset({"place", "restaurant"}), frozenset({"topic", "equipment"}), frozenset({"product", "equipment"}),
              frozenset({"article", "document"}), frozenset({"topic", "project"}),
              frozenset({"product", "organization"}), frozenset({"topic", "organization"}),
              frozenset({"audio_equipment", "product"}), frozenset({"audio_equipment", "equipment"})}
AUTO_FUZZY = 0.95
CANDIDATE_FUZZY = 0.82


def _stem(w: str) -> str:
    """Very light plural folding so 'heron'/'herons' and 'lens'/'lenses' name the same entity."""
    if w in {"lens", "series", "species", "news", "canvas", "gas", "bias", "atlas", "iris", "bonus", "focus"}:
        return w
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("ses"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", s.lower())
    s = re.sub(r"^(the|a|an) ", "", s.strip())
    return " ".join(_stem(w) for w in s.split())


def compatible(a: str, b: str) -> bool:
    return a == b or frozenset({a, b}) in COMPATIBLE


_LEGAL = {"inc", "llc", "ltd", "co", "corp", "corporation", "company", "plc", "gmbh", "incorporated", "limited", "lp", "llp"}
_TITLES = {"mr", "mrs", "ms", "miss", "dr", "mstr"}
_DOMAIN = re.compile(r"^(?:www\.)?([a-z0-9-]+)(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|co|us|edu|gov|travel|aero)$")


def variants(name: str, type_: str) -> list[str]:
    """Other spellings that denote the same entity, as normalized keys: legal suffixes, domains, "d/b/a", "LAST/FIRST", "City, ST (CODE)"."""
    n = name.strip()
    out: list[str] = []
    if type_ == "person":
        if "/" in n and " " not in n:                                      # airline style EXAMPLE/ROBIN
            last, _, first = n.partition("/")
            n = f"{first} {last}"
        toks = [t for t in re.findall(r"[a-z]+", n.lower()) if t not in _TITLES]
        out.append(" ".join(toks))
    else:
        low = re.sub(r"\([^)]*\)", " ", n.lower()).strip()
        parts = re.split(r"\s+d/?b/?a\s+", low)
        for part in parts:
            part = part.strip()
            m = _DOMAIN.match(part)
            if m:
                out.append(m.group(1))                                      # united.com -> united
                continue
            if type_ == "place" and "," in part:
                out.append(part.split(",")[0])                              # Washington, DC, US -> washington
            toks = re.findall(r"[a-z0-9]+", part)
            while toks and toks[-1] in _LEGAL:
                toks.pop()
            out.append(" ".join(toks))
    return [norm(v) for v in dict.fromkeys(v for v in out if v)]


@dataclass
class Resolution:
    kind: str                                  # exact | new | ambiguous | skip (a bare surname/first name: not an entity worth a question)
    object_id: str | None = None
    candidates: list[dict] = field(default_factory=list)


class EntityIndex:
    def __init__(self, objects: dict[str, KnowledgeObject]):
        self.objs = objects
        self.names: dict[str, set[str]] = {}
        self.people: dict[tuple[str, str], set[str]] = {}                     # (first, last) -> person ids, ignoring middle names
        self.lasts: set[str] = set()
        self.firsts: set[str] = set()
        for o in objects.values():
            self._index(o)

    def _index(self, o: KnowledgeObject) -> None:
        for n in (o.title, *o.aliases):
            self.names.setdefault(norm(n), set()).add(o.id)
            if o.type == "person":
                toks = variants(n, "person")[0].split() if variants(n, "person") else []
                if len(toks) >= 2:
                    self.people.setdefault((toks[0], toks[-1]), set()).add(o.id)
                    self.firsts.add(toks[0])
                    self.lasts.add(toks[-1])

    def add(self, o: KnowledgeObject) -> None:
        self.objs[o.id] = o
        self._index(o)

    def resolve(self, name: str, type_: str, aliases: list[str] | None = None) -> Resolution:
        keys = [norm(name), *(norm(a) for a in (aliases or []))]
        for nm in (name, *(aliases or [])):
            keys += variants(nm, type_)
        keys = list(dict.fromkeys(keys))
        exact = {i for k in keys for i in self.names.get(k, ()) if compatible(self.objs[i].type, type_)}
        if not exact and type_ == "person":
            toks = (variants(name, "person") or [""])[0].split()
            if len(toks) >= 2 and len(self.people.get((toks[0], toks[-1]), ())) == 1:   # "Robin Example" is "Robin Lee Example": same first and last name
                exact = set(self.people[(toks[0], toks[-1])])
            elif len(toks) == 1 and toks[0] in self.lasts and toks[0] not in self.firsts:
                return Resolution("skip")                                                # a bare surname ("Example"): too vague to be its own person
        if len(exact) == 1:
            (oid,) = exact
            return Resolution("exact", oid, [self._cand(oid, 1.0, "exact name/alias match")])
        if len(exact) > 1:
            return Resolution("ambiguous", None, [self._cand(i, 1.0, "exact name/alias match (several objects)") for i in sorted(exact)])
        if type_ == "organization" and re.search(r"\bd/?b/?a\b", name.lower()):
            return Resolution("new")           # "X DBA Y" is a distinct company trading under a brand (a regional carrier "DBA United Express"), not the brand itself
        n = keys[0]
        cands: list[dict] = []
        for o in self.objs.values():
            if not compatible(o.type, type_):
                continue
            if type_ == "organization" and o.type == "topic":
                continue                                   # a company ("KEH Camera") is not the generic topic its name happens to contain ("Camera")
            if type_ == "place" and re.search(r"\d", o.title):
                continue                                   # a street address is not "the same place" as a state or city that merely appears in it
            for t in (o.title, *o.aliases):
                nt = norm(t)
                ratio = SequenceMatcher(None, n, nt).ratio()
                a, b = set(n.split()), set(nt.split())
                small = min(a, b, key=len)
                # a longer name that contains the shorter one ("Autofocus" in "Autofocus Techniques"): 2+ tokens, or one substantial word
                contained = (a < b or b < a) and (len(small) >= 2 or (type_ != "person" and len(next(iter(small))) >= 5))
                if type_ == "person" and (a < b or b < a):
                    cands.append(self._cand(o.id, round(ratio, 2), "partial name match"))
                    break
                if ratio >= CANDIDATE_FUZZY or contained:
                    cands.append(self._cand(o.id, round(ratio, 2), "similar name" if not contained else "name contained in the other"))
                    break
        if not cands:
            return Resolution("new")
        if type_ != "person" and len(cands) == 1 and cands[0]["score"] >= AUTO_FUZZY:
            return Resolution("exact", cands[0]["id"], cands)
        return Resolution("ambiguous", None, sorted(cands, key=lambda c: -c["score"])[:5])

    def _cand(self, oid: str, score: float, why: str) -> dict:
        o = self.objs[oid]
        return {"id": oid, "title": o.title, "type": o.type, "score": score, "why": why}
