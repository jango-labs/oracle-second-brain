"""BrainService: the single set of read capabilities used by the HTTP API and the MCP adapter (no duplicated retrieval logic)."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

from ..ai.base import AIProvider
from ..config import Settings
from ..ingest.pipeline import load_normalized
from ..knowledge.models import KnowledgeObject, TemporalState
from ..knowledge.vault import Vault
from ..processor.resolve import norm
from ..search.retrieve import Query, Retriever
from ..search.store import IndexStore
from ..sources import SourceRepository
from . import health as health_mod
from .ask import Asker

TODAY = date.today


class NotFound(KeyError):
    pass


_IMG_CACHE: dict = {}                      # vault dir -> (file fingerprint, {object id: image path}); BrainService is rebuilt per request


class BrainService:
    def __init__(self, settings: Settings, conn: sqlite3.Connection, provider: AIProvider | None = None, connectors=None):
        self.s, self.conn, self.provider = settings, conn, provider
        self.connectors = connectors
        self.vault = Vault(settings.vault_dir) if (settings.vault_dir / "_System" / "Schemas").is_dir() else None
        self.store = IndexStore(settings)
        self.retriever = Retriever(self.store, conn, provider, settings.ai.max_semantic_distance, settings.ai.semantic_band)
        self.repo = SourceRepository(settings, conn)
        self.asker = Asker(self.retriever, provider, live_search=(connectors.live_search if connectors else None), upcoming=self.upcoming_text, image_for=self.image_url, audio=self.audio_summary, audio_answer=self.audio_answer)

    # ---- search / ask ----
    def search(self, query: str, scopes: list[str] | None = None, k: int = 8, object_types: list[str] | None = None,
               as_of: date | None = None, include_history: bool | None = None) -> dict:
        res = self.retriever.retrieve(Query(query, scopes=scopes or ["brain"], k=k, object_types=object_types, as_of=as_of,
                                            include_history=include_history))
        notes: list[str] = []
        if self.connectors:
            extra = self.connectors.live_search(query, scopes or ["brain"], notes)
            for i, e in enumerate(extra, len(res.evidence) + 1):
                e.id = f"E{i}"
                res.evidence.append(e)
        out = json.loads(res.model_dump_json())
        if notes:
            out["connector_notes"] = notes          # unavailable connectors degrade gracefully and say so
        return out

    # ---- entities ----
    def _object(self, ref: str) -> KnowledgeObject:
        if self.vault is None:
            raise NotFound(ref)
        try:
            return self.vault.get(ref)
        except KeyError:
            hits = self.vault.find(ref)
            if len(hits) == 1:
                return hits[0]
            if not hits:
                hits = [o for o in self.vault.all() if norm(ref) and norm(ref) in norm(o.title)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                raise NotFound(f"'{ref}' is ambiguous: " + ", ".join(f"{o.title} ({o.id})" for o in hits[:6]))
            raise NotFound(ref)

    def get_entity(self, ref: str, include_history: bool = True) -> dict:
        o = self._object(ref)
        d = json.loads(o.model_dump_json())
        if not include_history:
            d["facts"] = [f for f in d["facts"] if f["state"] == "CURRENT"]
        titles = {x.id: x.title for x in self.vault.all()}
        d["relationships"] = [{**r, "target_title": titles.get(r["target"])} for r in d["relationships"]]
        d["backlinks"] = [{"id": i, "title": titles.get(i), "type": t} for i, t in self.vault.backlinks(o.id)]
        d["body"] = o.body
        return d

    def get_relationships(self, ref: str, depth: int = 1) -> dict:
        o = self._object(ref)
        objs = self.vault.scan()[0]
        seen, frontier, edges = {o.id}, {o.id}, []
        for _ in range(max(1, min(depth, 3))):
            nxt = set()
            for oid in frontier:
                cur = objs.get(oid)
                if not cur:
                    continue
                for r in cur.relationships:
                    edges.append({"from": oid, "type": r.type, "to": r.target, "state": r.state.value, "confidence": r.confidence.value,
                                  "sources": sorted({e.source_id for e in r.evidence})})
                    nxt.add(r.target)
                for other in objs.values():
                    for r in other.relationships:
                        if r.target == oid:
                            edges.append({"from": other.id, "type": r.type, "to": oid, "state": r.state.value,
                                          "confidence": r.confidence.value, "sources": sorted({e.source_id for e in r.evidence})})
                            nxt.add(other.id)
            frontier = nxt - seen
            seen |= nxt
        uniq = {(e["from"], e["type"], e["to"]): e for e in edges}
        return {"root": o.id, "nodes": [{"id": i, "title": objs[i].title, "type": objs[i].type} for i in seen if i in objs],
                "edges": list(uniq.values())}

    def get_sources(self, ref: str) -> list[dict]:
        """Sources supporting an entity (by object ref) or details for a source id."""
        if ref.startswith("src-"):
            row = self.repo.get(ref)
            if row is None:
                raise NotFound(ref)
            return [self._source_dict(row)]
        o = self._object(ref)
        out: dict[str, dict] = {}
        for f in o.facts:
            for e in f.evidence:
                d = out.setdefault(e.source_id, {"source_id": e.source_id, "title": e.source_title, "facts": [], "locators": []})
                d["facts"].append(f.id)
                if e.locator and e.locator not in d["locators"]:
                    d["locators"].append(e.locator)
        for sid, d in out.items():
            row = self.repo.get(sid)
            if row:
                d.update(self._source_dict(row))
        return list(out.values())

    def _source_dict(self, row) -> dict:
        return {"source_id": row["source_id"], "title": row["title"], "source_type": row["source_type"], "original_location": row["original_location"],
                "captured_at": row["captured_at"], "processing_state": row["processing_state"], "user_context": row["user_context"],
                "view_original": f"/v1/sources/{row['source_id']}/original", "content_sha256": row["content_sha256"]}

    def read_source(self, source_id: str, locator: str | None = None, max_chars: int = 6000) -> dict:
        row = self.repo.get(source_id)
        if row is None:
            raise NotFound(source_id)
        doc = load_normalized(self.s, source_id)
        if doc is None:
            return {**self._source_dict(row), "text": None, "note": f"not available as text (state: {row['processing_state']})"}
        segs = [s for s in doc.segments if not locator or locator.lower() in s.locator.lower()]
        text, parts = 0, []
        for s in segs:
            if text + len(s.text) > max_chars:
                break
            parts.append({"locator": s.locator, "text": s.text})
            text += len(s.text)
        return {**self._source_dict(row), "title": doc.title, "author": doc.author, "segments": parts, "truncated": len(parts) < len(segs),
                "warnings": doc.warnings}

    # ---- projects ----
    def get_project(self, ref: str) -> dict:
        o = self._object(ref)
        if o.type != "project":
            raise NotFound(f"{o.title} is a {o.type}, not a project")
        objs = self.vault.scan()[0]
        a = o.attrs

        def ref_list(key):
            return [{"id": i, "title": objs[i].title, "status": objs[i].attrs.get("decision_status"), "decided_on": str(objs[i].attrs.get("decided_on") or "")}
                    for i in (a.get(key) or []) if i in objs]

        decisions = ref_list("key_decisions") + [{"id": d.id, "title": d.title, "status": d.attrs.get("decision_status"),
                                                   "decided_on": str(d.attrs.get("decided_on") or "")}
                                                  for d in objs.values() if d.type == "decision" and d.attrs.get("project") == o.id
                                                  and d.id not in (a.get("key_decisions") or [])]
        srcs = self.get_sources(o.id) if o.facts else []
        return {"id": o.id, "title": o.title, "status": a.get("project_status"), "start_date": str(a.get("start_date") or ""), "goal": a.get("goal"),
                "architecture": a.get("architecture"), "key_decisions": decisions, "open_decisions": a.get("open_decisions") or [],
                "next_actions": a.get("next_actions") or [], "related": ref_list("related"), "summary": o.summary,
                "current_facts": [f.statement for f in o.facts if f.state == TemporalState.CURRENT],
                "sources": srcs, "updated": str(o.updated)}

    def list_projects(self, status: str | None = None) -> list[dict]:
        out = []
        for o in (self.vault.all() if self.vault else []):
            if o.type == "project" and (not status or o.attrs.get("project_status") == status):
                out.append({"id": o.id, "title": o.title, "status": o.attrs.get("project_status"), "goal": o.attrs.get("goal"),
                            "next_actions": o.attrs.get("next_actions") or [], "updated": str(o.updated)})
        return sorted(out, key=lambda p: p["updated"], reverse=True)

    # ---- timeline ----
    def get_timeline(self, start: date | None = None, end: date | None = None, kinds: list[str] | None = None, limit: int = 200) -> list[dict]:
        """Evidence-based timeline. Entries carry an `occurrence` flag: a mention or plan is never presented as something that happened."""
        if not self.vault:
            return []
        today = TODAY()
        items: list[dict] = []

        def d(v):
            if v is None:
                return None
            if isinstance(v, datetime):
                return v.date()
            return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])

        for o in self.vault.all():
            a = o.attrs
            srcs = sorted({e.source_id for f in o.facts for e in f.evidence})
            base = {"object_id": o.id, "title": o.title, "type": o.type, "sources": srcs, "summary": o.summary}
            if o.type == "trip":
                status = a.get("trip_status")
                occ = "confirmed" if status in ("completed", "underway") else "cancelled" if status == "cancelled" else "planned"
                if a.get("start_date"):
                    items.append({**base, "date": d(a["start_date"]), "end": d(a.get("end_date")), "kind": "trip", "occurrence": occ, "status": status})
            elif o.type == "event":
                occ = {"confirmed_occurred": "confirmed", "cancelled": "cancelled", "mentioned_only": "mentioned"}.get(a.get("occurred"), "planned")
                if a.get("event_date"):
                    items.append({**base, "date": d(a["event_date"]), "end": d(a.get("end_date")), "kind": "event", "occurrence": occ})
            elif o.type == "decision" and a.get("decided_on"):
                items.append({**base, "date": d(a["decided_on"]), "kind": "decision", "occurrence": "confirmed" if a.get("decision_status") in ("decided", "revisited", "reversed") else "planned",
                              "status": a.get("decision_status")})
            elif o.type == "project" and a.get("start_date"):
                items.append({**base, "date": d(a["start_date"]), "kind": "project", "occurrence": "confirmed", "status": a.get("project_status")})
            elif o.type == "journal_entry" and a.get("entry_date"):
                items.append({**base, "date": d(a["entry_date"]), "kind": "journal", "occurrence": "confirmed"})
            elif o.type == "purchase" and a.get("purchased_on"):
                items.append({**base, "date": d(a["purchased_on"]), "kind": "purchase", "occurrence": "confirmed"})
            for f in o.facts:           # dated knowledge changes (e.g. a preference superseded)
                if f.effective_from and f.state != TemporalState.CURRENT and o.type in ("preference", "decision"):
                    items.append({**base, "date": d(f.effective_from), "kind": "change", "occurrence": "confirmed", "title": f"{o.title}: {f.statement}",
                                  "status": f.state.value})
        for r in self.conn.execute("SELECT source_id, title, captured_at, source_type FROM sources ORDER BY captured_at DESC LIMIT 100"):
            items.append({"object_id": None, "title": r["title"], "type": "source", "kind": "capture", "date": date.fromisoformat(r["captured_at"][:10]),
                          "occurrence": "confirmed", "sources": [r["source_id"]], "summary": None})
        if start:
            items = [i for i in items if i["date"] >= start]
        if end:
            items = [i for i in items if i["date"] <= end]
        if kinds:
            items = [i for i in items if i["kind"] in kinds]
        items.sort(key=lambda i: (i["date"], i["title"]), reverse=True)
        for i in items:
            i["date"] = i["date"].isoformat()
            i["end"] = i["end"].isoformat() if i.get("end") else None
        return items[:limit]

    # ---- dashboard & health ----
    def recent_captures(self, limit: int = 15) -> list[dict]:
        return [self._source_dict(r) for r in self.conn.execute("SELECT * FROM sources ORDER BY captured_at DESC LIMIT ?", (limit,))]

    def recent_knowledge(self, limit: int = 15) -> list[dict]:
        objs = sorted((o for o in (self.vault.all() if self.vault else []) if o.type != "source"), key=lambda o: o.updated, reverse=True)
        return [{"id": o.id, "title": o.title, "type": o.type, "updated": str(o.updated), "summary": o.summary} for o in objs[:limit]]

    def trips_to_confirm(self) -> list[dict]:
        """Trips that were only booked/planned and whose dates have passed: the Brain asks instead of assuming they happened."""
        today = TODAY()
        out = []
        for o in (self.vault.all() if self.vault else []):
            if o.type != "trip" or o.attrs.get("trip_status") not in ("booked", "planned", "idea"):
                continue
            end = o.attrs.get("end_date") or o.attrs.get("start_date")
            try:
                last = end if isinstance(end, date) and not isinstance(end, datetime) else date.fromisoformat(str(end)[:10])
            except (TypeError, ValueError):
                continue
            if last < today:
                out.append({"id": o.id, "title": o.title, "start_date": str(o.attrs.get("start_date") or ""), "end_date": str(o.attrs.get("end_date") or ""),
                            "status": o.attrs.get("trip_status")})
        return sorted(out, key=lambda t: t["end_date"], reverse=True)

    def warranties_due(self, lead_days: int = 60) -> list[dict]:
        """Active warranties ending within lead_days (or already ended) that the user has not answered or snoozed."""
        today = TODAY()
        out = []
        for o in (self.vault.all() if self.vault else []):
            if o.type != "warranty" or o.attrs.get("warranty_status", "active") != "active":
                continue
            try:
                end = o.attrs.get("end_date")
                end = end if isinstance(end, date) and not isinstance(end, datetime) else date.fromisoformat(str(end)[:10])
                snooze = o.attrs.get("remind_after")
                if snooze:
                    snooze = snooze if isinstance(snooze, date) and not isinstance(snooze, datetime) else date.fromisoformat(str(snooze)[:10])
                    if snooze > today:
                        continue
            except (TypeError, ValueError):
                continue
            days = (end - today).days
            if days <= lead_days:
                out.append({"id": o.id, "title": o.title, "provider": o.attrs.get("provider") or "", "plan": o.attrs.get("plan") or "",
                            "end_date": str(end), "days_left": days})
        return sorted(out, key=lambda w: w["end_date"])

    IMAGE_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

    def _image_map(self) -> dict:
        """object id -> image file, for notes that have a cover/photo. One vault scan, cached briefly (a scan costs seconds; Ask asks per evidence item)."""
        sig = self.vault._signature() if self.vault else None
        cached = _IMG_CACHE.get(str(self.vault.root)) if self.vault else None
        if cached and cached[0] == sig:
            return cached[1]
        out: dict = {}
        if self.vault:
            paths = self.vault._paths()
            root = self.vault.root.resolve()
            for o in self.vault.all():
                rel = o.attrs.get("cover") or o.attrs.get("image")
                note = paths.get(o.id)
                if not rel or note is None:
                    continue
                p = (note.parent / str(rel)).resolve()
                if root in p.parents and p.suffix.lower() in self.IMAGE_EXT and p.is_file():       # only real images inside the vault
                    out[o.id] = p
            for o in self.vault.all():            # a purchase shows the picture of the product it was for
                ref = o.attrs.get("product")
                if o.id not in out and isinstance(ref, str) and ref in out:
                    out[o.id] = out[ref]
        if self.vault:
            _IMG_CACHE[str(self.vault.root)] = (sig, out)
        return out

    def media_path(self, object_id: str):
        return self._image_map().get(object_id)

    def image_url(self, object_id: str) -> str | None:
        return f"/v1/media/{object_id}" if object_id in self._image_map() else None

    def collection(self, type_: str = "album", q: str | None = None, limit: int = 500) -> list[dict]:
        out = []
        for o in (self.vault.all() if self.vault else []):
            if o.type != type_:
                continue
            hay = f"{o.title} {o.attrs.get('vendor') or ''} {o.attrs.get('brand') or ''} {o.attrs.get('category') or ''} {' '.join(o.attrs.get('artists') or [])} {o.attrs.get('label') or ''} {' '.join(o.attrs.get('genres') or [])} {' '.join(o.attrs.get('styles') or [])}".lower()
            if q and q.lower() not in hay:
                continue
            a = o.attrs
            out.append({"id": o.id, "title": o.title, "artists": a.get("artists") or [], "year": a.get("release_year"), "label": a.get("label"),
                        "genres": a.get("genres") or [], "format": a.get("format"), "image": self.image_url(o.id), "url": a.get("discogs_url"),
                        "vendor": a.get("vendor"), "date": str(a.get("purchased_on") or "") or None, "amount": a.get("amount"), "brand": a.get("brand"),
                        "category": a.get("category"), "status": a.get("item_status"), "order": a.get("order_number")})
        if type_ == "purchase":
            return sorted(out, key=lambda x: x["date"] or "", reverse=True)[:limit]
        return sorted(out, key=lambda x: x["title"].lower())[:limit]

    # ---- audio equipment ----
    def _audio_objs(self):
        objs = self.vault.scan()[0] if self.vault else {}
        gear = {i: o for i, o in objs.items() if o.type == "audio_equipment"}
        users: dict[str, list] = {}
        for o in objs.values():
            for r in o.relationships:
                if r.type == "primary_playback_device" and r.target in gear:
                    users.setdefault(r.target, []).append(o)
        return objs, gear, users

    def _audio_card(self, o, users) -> dict:
        a = o.attrs
        role = next((r.note for r in o.relationships if r.type == "part_of" and r.note and r.note.startswith("role:")), None)
        return {"id": o.id, "title": o.title, "manufacturer": a.get("manufacturer"), "model": a.get("model"), "kind": a.get("kind"), "status": a.get("ownership_status"),
                "image": self.image_url(o.id), "needs_photo": bool(a.get("needs_photo")), "formats": a.get("playback_formats") or [], "role": role[6:].strip() if role else None,
                "collection_count": len(users.get(o.id, [])), "price": a.get("purchase_price"), "manual_url": a.get("manual_url"), "manufacturer_url": a.get("manufacturer_url")}

    def audio_list(self, status: str | None = None, q: str | None = None) -> list[dict]:
        _, gear, users = self._audio_objs()
        out = []
        for o in gear.values():
            c = self._audio_card(o, users)
            if status and c["status"] != status:
                continue
            hay = f"{o.title} {c['manufacturer']} {c['model']} {c['kind']} {' '.join(o.aliases)}".lower()
            if q and q.lower() not in hay:
                continue
            out.append(c)
        return sorted(out, key=lambda c: (c["status"] != "owned", (c["manufacturer"] or "").lower(), (c["model"] or "").lower()))

    def audio_detail(self, ref: str) -> dict:
        objs, gear, users = self._audio_objs()
        o = self._object(ref)
        if o.id not in gear:
            raise NotFound(ref)
        c = self._audio_card(o, users)
        titles = {i: x.title for i, x in objs.items()}
        rels = [{"type": r.type, "target": r.target, "title": titles.get(r.target, r.target), "note": r.note, "confidence": str(r.confidence)} for r in o.relationships]
        incoming = [{"type": r.type, "source": x.id, "title": x.title} for x in objs.values() if x.id != o.id and x.type == "audio_equipment" for r in x.relationships if r.target == o.id]
        albums = sorted(users.get(o.id, []), key=lambda x: x.title.lower())
        return {**c, "aliases": o.aliases, "links": o.attrs.get("links") or [], "images": [f"/v1/media/{o.id}"] if c["image"] else [],
                "facts": [{"statement": f.statement, "confidence": str(f.confidence), "origin": str(f.origin)} for f in o.facts if f.state == TemporalState.CURRENT],
                "relationships": rels, "incoming": incoming, "acquired_on": str(o.attrs.get("acquired_on") or "") or None, "serial_number": o.attrs.get("serial_number"),
                "location": o.attrs.get("location"), "warranty": o.attrs.get("warranty"), "description": o.attrs.get("description"),
                "collection": [{"id": a.id, "title": a.title, "image": self.image_url(a.id)} for a in albums[:60]], "collection_total": len(albums)}

    def audio_system(self) -> dict:
        objs, gear, users = self._audio_objs()
        sysn = objs.get("system-mcintosh-bw-two-channel")
        if sysn is None:
            return {"system": None}
        comps = []
        for cid in sysn.attrs.get("components") or []:
            if cid in gear:
                comps.append(self._audio_card(gear[cid], users))
        priced = [c["price"] for c in comps if isinstance(c.get("price"), (int, float))]
        return {"system": {"id": sysn.id, "title": sysn.title, "status": sysn.attrs.get("system_status"),
                           "facts": [f.statement for f in sysn.facts if f.state == TemporalState.CURRENT]},
                "components": comps, "budget": {"known_total": sum(priced) if priced else None, "priced": len(priced), "unpriced": len(comps) - len(priced)}}

    def audio_summary(self) -> str:
        """Plain-text inventory for audio questions: statuses, playback devices, planned system, manuals and prices come from code, not from the model."""
        objs, gear, users = self._audio_objs()
        if not gear:
            return ""
        owned = [o for o in gear.values() if o.attrs.get("ownership_status") in ("owned", "installed")]
        planned = [o for o in gear.values() if o.attrs.get("ownership_status") in ("planned", "considering", "ordered")]
        line = lambda o: f"{o.title} [{o.attrs.get('kind')}]"
        out = [f"AUDIO EQUIPMENT INVENTORY (from your documents):",
               f"OWNED ({len(owned)}): " + "; ".join(line(o) for o in sorted(owned, key=lambda x: x.title)),
               f"PLANNED, NOT PURCHASED, NOT OWNED ({len(planned)}): " + "; ".join(line(o) for o in sorted(planned, key=lambda x: x.title))]
        sysn = objs.get("system-mcintosh-bw-two-channel")
        if sysn:
            roles = []
            for cid in sysn.attrs.get("components") or []:
                g = gear.get(cid)
                role = next((r.note[6:].strip() for r in g.relationships if r.type == "part_of" and r.note) if g else [], None)
                roles.append(f"{role or 'component'}: {g.title}" if g else cid)
            out.append(f"PLANNED SYSTEM '{sysn.title}' (status {sysn.attrs.get('system_status')}; a grouping only, nothing bought or connected): " + "; ".join(roles))
        for dev, fmt in (("audio-project-debut-evo-2", "vinyl records"), ("audio-rotel-rcc-1055", "CDs"), ("audio-sony-tc-we475", "cassettes"), ("audio-pioneer-bdp-51fd", "Blu-ray discs")):
            if dev in gear:
                out.append(f"PRIMARY PLAYBACK DEVICE for {fmt}: {gear[dev].title} ({len(users.get(dev, []))} items in your collection)")
        bymake: dict[str, list[str]] = {}
        for o in planned:
            bymake.setdefault(o.attrs.get("manufacturer") or "other", []).append(o.title)
        out.append("PLANNED PURCHASES BY MANUFACTURER (not owned): " + " | ".join(f"{m}: " + "; ".join(sorted(t)) for m, t in sorted(bymake.items())))
        for fmt, label in (("cd", "CD PLAYERS OWNED (devices that play CDs)"), ("vinyl", "TURNTABLES OWNED"), ("cassette", "CASSETTE DECKS OWNED")):
            devs = [o.title for o in owned if fmt in (o.attrs.get("playback_formats") or [])]
            out.append(f"{label}: " + ("; ".join(sorted(devs)) if devs else "none"))
        out.append("(a Blu-ray player is not counted as a CD player here; only devices whose recorded formats include CD are listed)")
        photos = [o.title for o in gear.values() if self.image_url(o.id)]
        out.append("PHOTOS ON FILE (they are shown together with the answer, so never say there are no pictures for these): " + "; ".join(sorted(photos)))
        man = [f"{o.title}: {o.attrs['manual_url']}" for o in gear.values() if o.attrs.get("manual_url")]
        if man:
            out.append("MANUAL / SUPPORT LINKS: " + "; ".join(man))
        prices = [(o.title, o.attrs.get("purchase_price")) for o in planned if isinstance(o.attrs.get("purchase_price"), (int, float))]
        out.append("PRICES: " + ("; ".join(f"{t} ${p:,.0f}" for t, p in prices) + f" (total of known prices ${sum(p for _, p in prices):,.0f}; the rest have no recorded price)" if prices
                                 else "no prices are recorded for any planned item, so no cost estimate can be given from your data."))
        return "\n".join(out)

    def audio_answer(self, question: str) -> str | None:
        """Exact answers to plain inventory questions (owned / planned / by maker / CD players / cassette decks / the planned system), built from the notes."""
        import re as _re

        q = question.lower()
        objs, gear, users = self._audio_objs()
        if not gear:
            return None
        title = lambda o: o.title
        owned = sorted((o for o in gear.values() if o.attrs.get("ownership_status") in ("owned", "installed")), key=title)
        planned = sorted((o for o in gear.values() if o.attrs.get("ownership_status") in ("planned", "considering", "ordered")), key=title)
        fmt_devs = lambda f: [o for o in owned if f in (o.attrs.get("playback_formats") or [])]
        bullets = lambda items: "\n".join(f"- {o.title}" for o in items)
        if _re.search(r"(plan|planning|going|want|intend)\w* to (buy|purchase|get)|planned (purchase|equipment|components)|equipment to buy|what .* (will|would) i buy", q):
            makers = {"mcintosh": "McIntosh", "bowers": "Bowers & Wilkins", "b&w": "Bowers & Wilkins", "audioquest": "AudioQuest"}
            hit = next((m for k, m in makers.items() if k in q), None)
            items = [o for o in planned if not hit or o.attrs.get("manufacturer") == hit]
            if items:
                return f"You are PLANNING to buy these{f' {hit}' if hit else ''} items (none is purchased or owned yet):\n{bullets(items)}"
        if _re.search(r"cd (players?|changers?|decks?)", q) and _re.search(r"\b(own|have|got)\b", q):
            d = fmt_devs("cd")
            if d:
                prim = [o.title for o in d if users.get(o.id)]
                return f"You own {len(d)} CD players:\n{bullets(d)}" + (f"\nThe primary CD playback device for your {sum(len(users[o.id]) for o in d if users.get(o.id))} CDs is the {prim[0]}." if prim else "")
        if _re.search(r"cassette", q) and _re.search(r"equipment|play|deck|player|own|have", q):
            d = fmt_devs("cassette")
            if d:
                return f"You own this equipment for playing cassettes:\n{bullets(d)}"
        if _re.search(r"(turntable|record player)s?", q) and _re.search(r"which|what|do i (own|have)|plays?", q) and not _re.search(r"plan|buy|mt5|picture|photo|show", q):
            d = fmt_devs("vinyl")
            if d:
                return f"You own the {d[0].title}; it is the primary playback device for your {len(users.get(d[0].id, []))} vinyl records (a logical link, not a record loaded on it)."
        if _re.search(r"(audio equipment|audio gear|hi-?fi|stereo equipment)", q) and _re.search(r"\b(own|have|currently)\b", q) and not _re.search(r"plan|buy|want", q):
            return f"You currently own {len(owned)} pieces of audio equipment:\n{bullets(owned)}"
        if _re.search(r"two-channel|planned (audio )?system|mcintosh (and|&) b", q) and _re.search(r"component|part of|include|what|which", q):
            sy = self.audio_system()
            if sy.get("system"):
                lines = "\n".join(f"- {c['role'] or 'Component'}: {c['title']}" for c in sy["components"])
                return f"The planned McIntosh & B&W Two-Channel System has {len(sy['components'])} components (a logical grouping; nothing is purchased, installed or connected yet):\n{lines}"
        return None

    def upcoming_text(self) -> tuple[str, set[str]]:
        """Plain-text list of trips/events dated today or later (not cancelled/completed), with their current facts, for 'next ...' questions."""
        if not self.vault:
            return "", set()
        t = TODAY()
        lines = []
        past = {i["object_id"] for i in self.get_timeline(None, t - timedelta(days=1), ["trip", "event"], 500)}
        past |= {o.id for o in self.vault.all() if o.type == "trip" and o.attrs.get("trip_status") in ("completed", "cancelled")}
        for i in self.get_timeline(t, t + timedelta(days=730), ["trip", "event"], 20)[::-1]:
            if i["occurrence"] not in ("planned", "confirmed"):
                continue
            o = self.vault.get(i["object_id"])
            facts = [f.statement for f in o.facts if f.state == TemporalState.CURRENT][:4]
            lines.append(f"- {i['title']} ({i.get('status') or i['occurrence']}) {i['date']}" + (f" to {i['end']}" if i.get("end") else "") + (": " + " ".join(facts) if facts else ""))
        text = (f"As of {t}, these are the ONLY upcoming trips/events in the Second Brain (dated today or later):\n" + "\n".join(lines)) if lines else \
               f"As of {t}, the Second Brain has NO trips or events dated today or later."
        return text, past - {i["object_id"] for i in self.get_timeline(t, t + timedelta(days=730), ["trip", "event"], 50) if i["occurrence"] in ("planned", "confirmed")}

    def upcoming(self, days: int = 30) -> list[dict]:
        t = TODAY()
        return [i for i in self.get_timeline(t, t + timedelta(days=days), ["trip", "event"]) if i["occurrence"] in ("planned", "confirmed")][::-1]

    def health(self, check_services: bool = True) -> dict:
        return health_mod.compute(self.s, self.conn, self.provider, self.vault, check_services)
