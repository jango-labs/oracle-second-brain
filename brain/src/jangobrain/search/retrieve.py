"""Hybrid retrieval: keyword (FTS5/BM25) + semantic (LanceDB) + metadata + graph + temporal + source signals, then rerank and
package evidence. Retrieval returns only relevant evidence; nothing sends the vault to a model wholesale."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel

from ..ai.base import AIProvider, ProviderUnavailable
from .store import IndexStore, fts_query

HISTORY_RE = re.compile(r"\b(used to|previously|originally|before|history|changed|why did|earlier|no longer|formerly|back then|"
                        r"first (decided|chose|thought)|was superseded|superseded)\b", re.I)
AS_OF_RE = re.compile(r"\bas of (\d{4}-\d{2}-\d{2})\b", re.I)
CONF_W = {"CONFIRMED": 1.1, "EXPLICIT": 1.1, "OBSERVED": 1.0, "INFERRED": 0.95, "UNCERTAIN": 0.8, "CONFLICTING": 0.85, "SUPERSEDED": 0.7}
KIND_W = {"fact": 1.15, "note": 1.0, "body": 0.95, "source": 1.0, "context": 0.9}
SCOPE_FILTERS = {"brain": ["brain"], "web": ["web"], "email": ["email"], "photos": ["photos"],
                 "everything": ["brain", "web", "email", "photos"]}
RRF_K = 60
MAX_SEMANTIC_DISTANCE = 0.42   # cosine distance above which a vector hit is not relevant (calibrated for nomic-embed-text)
SEMANTIC_BAND = 0.18


class SourceRef(BaseModel):
    source_id: str
    title: str | None = None
    locator: str | None = None
    url: str | None = None
    captured_at: str | None = None
    confidence: float | None = None
    view_original: str | None = None


class EvidenceItem(BaseModel):
    id: str
    kind: str
    text: str
    title: str = ""
    scope: str = "brain"
    object_id: str | None = None
    object_type: str | None = None
    fact_id: str | None = None
    state: str | None = None
    confidence: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    sources: list[SourceRef] = []
    score: float = 0.0
    signals: dict = {}
    image: str | None = None            # media URL of the note's cover/photo, when it has one


class RetrievalResult(BaseModel):
    query: str
    mode: str                         # hybrid | keyword_only
    scopes: list[str]
    entities: list[dict] = []
    history_intent: bool = False
    evidence: list[EvidenceItem] = []
    diagnostics: dict = {}


@dataclass
class Query:
    text: str
    scopes: list[str] = field(default_factory=lambda: ["brain"])
    object_types: list[str] | None = None
    kinds: list[str] | None = None
    as_of: date | None = None
    k: int = 8
    include_history: bool | None = None       # None = infer from wording


def _terms(q: str) -> list[str]:
    stop = {"the", "and", "for", "what", "which", "when", "where", "who", "how", "why", "did", "does", "are", "was", "were", "my",
            "me", "of", "to", "in", "on", "is", "it", "do", "about", "with", "that", "this", "have", "has", "had"}
    return [t for t in re.findall(r"[a-z0-9/]+", q.lower()) if len(t) > 1 and t not in stop]


class Retriever:
    def __init__(self, store: IndexStore, conn: sqlite3.Connection, provider: AIProvider | None,
                 max_distance: float = MAX_SEMANTIC_DISTANCE, band: float = SEMANTIC_BAND):
        self.store, self.conn, self.provider, self.max_distance, self.band = store, conn, provider, max_distance, band

    # ---- entity linking ----
    def link_entities(self, text: str) -> list[dict]:
        def flat(x: str) -> str:
            return re.sub(r"[^a-z0-9/ ]+", " ", re.sub(r"['\u2019]", "", x.lower()))        # "Abe's" and "Abes" are the same word
        low = " " + flat(text) + " "
        out = []
        for r in self.store.db.execute("SELECT id, type, title, aliases FROM nodes"):
            names = [r["title"], *json.loads(r["aliases"] or "[]")]
            for n in names:
                nn = flat(n).strip()
                if len(nn) >= 4 and f" {nn} " in low:
                    out.append({"id": r["id"], "type": r["type"], "title": r["title"]})
                    break
        return out

    def neighbors(self, ids: list[str]) -> set[str]:
        if not ids:
            return set()
        marks = ",".join("?" for _ in ids)
        rows = self.store.db.execute(
            f"SELECT dst AS n FROM edges WHERE src IN ({marks}) AND kind!='cites' UNION SELECT src FROM edges WHERE dst IN ({marks}) AND kind!='cites'",
            (*ids, *ids)).fetchall()
        return {r["n"] for r in rows} - set(ids)

    # ---- main ----
    def retrieve(self, q: Query) -> RetrievalResult:
        t0 = time.monotonic()
        scopes = sorted({s for sc in q.scopes for s in SCOPE_FILTERS.get(sc, [sc]) if s in ("brain", "web", "email", "photos")})   # never "protected"
        history = HISTORY_RE.search(q.text) is not None if q.include_history is None else q.include_history
        m = AS_OF_RE.search(q.text)
        as_of = q.as_of or (date.fromisoformat(m.group(1)) if m else None)
        marks = ",".join("?" for _ in scopes)
        where, args = f"c.scope IN ({marks})", list(scopes)
        lwhere = "scope IN (" + ",".join(f"'{s}'" for s in scopes) + ")"
        for col, vals in (("object_type", q.object_types), ("kind", q.kinds)):
            if vals:
                where += f" AND c.{col} IN ({','.join('?' for _ in vals)})"
                args += list(vals)
                lwhere += f" AND {col} IN ({','.join(repr(v) for v in vals)})"

        kw_rows = self.store.keyword(q.text, 60, where, tuple(args))
        kw_rank = {r["chunk_id"]: i for i, r in enumerate(kw_rows, 1)}
        sem_rank: dict[str, int] = {}
        sem_dist: dict[str, float] = {}
        mode, degraded = "keyword_only", None
        if self.provider and self.store.meta("dim"):
            try:
                v = self.provider.embed([q.text], "query")[0]
                raw = self.store.semantic(v, 60, lwhere)
                best = min((d for _, d in raw), default=1.0)
                hits = [(c, d) for c, d in raw if d <= min(self.max_distance, best + self.band)]
                for i, (cid, dist) in enumerate(hits, 1):
                    sem_rank[cid], sem_dist[cid] = i, dist
                mode = "hybrid"
            except ProviderUnavailable as e:
                degraded = f"semantic search unavailable: {str(e)[:120]}"
        elif self.provider:
            degraded = "no vectors indexed yet"

        entities = self.link_entities(q.text)
        ent_ids = [e["id"] for e in entities]
        neigh = self.neighbors(ent_ids)
        cand_ids = set(kw_rank) | set(sem_rank)
        rows = self.store.chunks_by_ids(list(cand_ids))
        # graph expansion: pull in the summary chunk of linked entities and their neighbours
        extra = [f"note:{i}" for i in (*ent_ids, *neigh)]
        for cid, r in self.store.chunks_by_ids(extra).items():
            if r["scope"] in scopes and cid not in rows:
                rows[cid] = r

        # co-source expansion: what a document says about an entity is often filed under other notes ("what did I buy from X" -> the
        # items sit on "Camera"/"Lens" notes extracted from X's order emails). Pull facts extracted from the same sources as the entity's own.
        co_ids: set[str] = set()
        named = [e["id"] for e in entities if e["type"] in ("organization", "person", "place", "event", "trip", "project")]    # not generic topics ("Camera")
        if named:
            marks_e = ",".join("?" for _ in named)
            sids: set[str] = set()
            for r in self.store.db.execute(f"SELECT source_ids FROM chunks WHERE kind='fact' AND state='CURRENT' AND object_id IN ({marks_e})", tuple(named)):
                sids |= set(json.loads(r["source_ids"] or "[]"))
            for sid in list(sids)[:12]:
                n_facts = self.store.db.execute("SELECT COUNT(*) FROM chunks WHERE kind='fact' AND state='CURRENT' AND source_ids LIKE ?", (f'%"{sid}"%',)).fetchone()[0]
                if n_facts > 40:
                    continue                                   # a big spreadsheet/catalogue is not "what this document says about X"
                for r in self.store.db.execute("SELECT chunk_id FROM chunks WHERE kind='fact' AND state='CURRENT' AND source_ids LIKE ? LIMIT 12", (f'%"{sid}"%',)):
                    co_ids.add(r["chunk_id"])            # (even if search already found it: it may have ranked too low to be shown)
                for r in self.store.db.execute("SELECT chunk_id FROM chunks WHERE kind='source' AND source_id=? LIMIT 2", (sid,)):
                    co_ids.add(r["chunk_id"])          # the document text itself carries the details no one-line fact does
            for cid, r in self.store.chunks_by_ids([c for c in co_ids if c not in rows]).items():
                rows[cid] = r
        rows = {c: r for c, r in rows.items() if r["scope"] in scopes}      # SQLite metadata is authoritative
        scored = []
        qterms = _terms(q.text)
        phrase = " ".join(qterms)
        for cid, r in rows.items():
            s = 0.0
            if cid in kw_rank:
                s += 1.0 / (RRF_K + kw_rank[cid])
            if cid in sem_rank:
                s += 1.0 / (RRF_K + sem_rank[cid])
            sig = {"keyword_rank": kw_rank.get(cid), "semantic_rank": sem_rank.get(cid)}
            if cid not in kw_rank and cid not in sem_rank:
                if not ent_ids:
                    continue                      # no lexical, semantic or entity link: not evidence
                s += (0.8 if cid in co_ids else 0.4) / (RRF_K + 1)            # graph-only candidate (co-source facts weigh a bit more)
                sig["graph_only"] = True
                if cid in co_ids:
                    sig["co_source"] = True
            mult = 1.0
            state = r["state"]
            if as_of and r["kind"] == "fact":
                f, t = r["effective_from"], r["effective_to"]
                valid = (not f or f <= as_of.isoformat()) and (not t or as_of.isoformat() < t)
                mult *= 1.25 if valid else 0.2
                sig["as_of"] = valid
            elif state == "SUPERSEDED":
                mult *= 1.1 if history else 0.45
            elif state == "PREVIOUS":
                mult *= 1.0 if history else 0.8
            elif state == "CURRENT" and history:
                mult *= 1.0
            mult *= CONF_W.get(r["confidence"] or "", 1.0) * KIND_W.get(r["kind"], 1.0)
            if r["object_id"] in ent_ids:
                mult *= 1.5
                sig["entity_match"] = True
            elif r["object_id"] in neigh:
                mult *= 1.15
                sig["graph_neighbor"] = True
            # rerank: query-term coverage and exact phrase
            text = (r["title"] + " " + r["text"]).lower()
            if qterms:
                cov = sum(1 for t in set(qterms) if t[:5] in text) / len(set(qterms))
                mult *= 0.7 + 0.6 * cov
                sig["coverage"] = round(cov, 2)
                if len(qterms) >= 2 and phrase in re.sub(r"[^a-z0-9/ ]+", " ", text):
                    mult *= 1.15
                    sig["phrase"] = True
            scored.append((s * mult, cid, r, sig))
        scored.sort(key=lambda x: -x[0])

        picked, per_obj = [], {}
        for sc, cid, r, sig in scored:
            key = r["object_id"] or r["source_id"]
            if per_obj.get(key, 0) >= 3:
                continue
            per_obj[key] = per_obj.get(key, 0) + 1
            picked.append((sc, r, sig))
            if len(picked) >= q.k:
                break
        if co_ids:
            # keep room for the facts that came out of the entity's own documents (the items on an order, the details of a booking): they rarely
            # share words with the question, so ranking alone would crowd them out behind loosely related notes
            have = {r["chunk_id"] for _, r, _ in picked}
            extra_co, per = [], {}
            overlap = lambda t: -sum(1 for w in set(qterms) if len(w) >= 4 and w[:5] in (t[2]["title"] + " " + t[2]["text"]).lower())      # facts that mention what was asked about ("camera") first
            rank = lambda t: (t[2]["kind"] != "source", not re.search(r"(?i)ordered|purchas|bought|\$\s?\d|price|delivered|shipped", t[2]["text"]), overlap(t), -t[0])
            for sc, cid, r, sig in sorted((x for x in scored if x[1] in co_ids), key=rank):
                key = r["object_id"] or r["source_id"]
                if cid not in have and per.get(key, 0) < 2:
                    per[key] = per.get(key, 0) + 1
                    extra_co.append((sc, r, sig))
                if len(extra_co) >= 5:
                    break
            keep = max(q.k - len(extra_co), 4)
            picked = picked[:keep] + extra_co
        evidence = [self._package(i, sc, r, sig) for i, (sc, r, sig) in enumerate(picked, 1)]
        return RetrievalResult(query=q.text, mode=mode, scopes=scopes, entities=entities, history_intent=history, evidence=evidence,
                               diagnostics={"keyword_hits": len(kw_rank), "semantic_hits": len(sem_rank), "candidates": len(rows),
                                            "degraded": degraded, "ms": round((time.monotonic() - t0) * 1000)})

    # ---- evidence packaging ----
    def _sources(self, r) -> list[SourceRef]:
        refs: dict[str, SourceRef] = {}
        meta = json.loads(r["meta"] or "{}")
        for e in meta.get("evidence", []):
            refs[e["source_id"]] = SourceRef(source_id=e["source_id"], title=e.get("source_title"), locator=e.get("locator"),
                                              url=e.get("location"), captured_at=e.get("captured_at"), confidence=e.get("confidence"))
        if r["source_id"]:
            refs[r["source_id"]] = SourceRef(source_id=r["source_id"], title=r["title"], locator=r["locator"], url=r["url"],
                                             captured_at=r["captured_at"])
        for sid in json.loads(r["source_ids"] or "[]"):
            refs.setdefault(sid, SourceRef(source_id=sid))
        for sid, ref in refs.items():  # enrich from the source repository
            row = self.conn.execute("SELECT title, original_location, captured_at FROM sources WHERE source_id=?", (sid,)).fetchone()
            if row:
                ref.title = ref.title or row["title"]
                ref.url = ref.url or row["original_location"]
                ref.captured_at = ref.captured_at or row["captured_at"]
                ref.view_original = f"/v1/sources/{sid}/original"
        return list(refs.values())

    def _package(self, i: int, score: float, r, sig: dict) -> EvidenceItem:
        return EvidenceItem(id=f"E{i}", kind=r["kind"], text=r["text"], title=r["title"] or "", scope=r["scope"], object_id=r["object_id"],
                            object_type=r["object_type"], fact_id=r["fact_id"], state=r["state"], confidence=r["confidence"],
                            effective_from=r["effective_from"], effective_to=r["effective_to"], sources=self._sources(r),
                            score=round(score * 1000, 3), signals={k: v for k, v in sig.items() if v not in (None, False)})
