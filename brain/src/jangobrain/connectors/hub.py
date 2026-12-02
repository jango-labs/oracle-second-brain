"""Connector hub: one normalized Brain Email / Calendar / Photos interface over provider adapters. Everything is READ ONLY.

Live search results are evidence (never copied into the vault). Durable capture is explicit and selective."""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta

from ..config import Settings
from ..search.retrieve import EvidenceItem, SourceRef
from ..secrets import SecretStore
from ..sources import SourceRepository, safe_name
from .calendar_ics import IcsCalendar
from .imap_email import ImapEmailProvider
from .models import CalendarEvent, EmailMessage, EmailSummary

log = logging.getLogger("jangobrain.connectors")
CALENDAR_INTENT = re.compile(r"\b(calendar|schedule|meeting|appointment|today|tomorrow|this week|next week|upcoming|what's on|when is|am i free)\b", re.I)
ATTACHMENT_OK = (".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".md", ".png", ".jpg", ".jpeg")


class Connectors:
    def __init__(self, settings: Settings, secrets: SecretStore, email_factory=None, calendar_factory=None, photos=None):
        self.s, self.secrets = settings, secrets
        self._email_factory = email_factory or self._default_email
        self._calendar_factory = calendar_factory or self._default_calendar
        self.photos = photos
        if photos is None and settings.connectors.photovault.enabled:
            from .photovault import PhotoVaultClient

            self.photos = PhotoVaultClient(settings.connectors.photovault.base_url, token=secrets.get("photovault_token"),
                                           timeout=settings.connectors.live_search_timeout_seconds)

    # ---- construction ----
    def _default_email(self, acct):
        pw = self.secrets.get(f"email_password_{acct.name}")
        if not pw:
            return None
        return ImapEmailProvider(acct.name, acct.provider, acct.user, pw, acct.host, acct.port, acct.mailboxes)

    def _default_calendar(self, cal):
        if cal.kind == "ics_file" and cal.path:
            return IcsCalendar(cal.name, path=cal.path)
        url = self.secrets.get(f"calendar_url_{cal.name}")
        return IcsCalendar(cal.name, url=url) if url else None

    def email_providers(self) -> dict:
        return {a.name: p for a in self.s.connectors.email if (p := self._email_factory(a)) is not None}

    def calendars(self) -> list:
        return [c for cal in self.s.connectors.calendars if (c := self._calendar_factory(cal)) is not None]

    def status(self) -> dict:
        cfg = self.s.connectors
        providers = self.email_providers()
        return {
            "email": [{"name": a.name, "provider": a.provider, "configured": True, "credentials": a.name in providers, "mode": "read-only"}
                      for a in cfg.email] or [{"configured": False, "note": "no email account configured"}],
            "calendar": [{"name": c.name, "kind": c.kind, "configured": True, "credentials": bool(self._calendar_factory(c)), "mode": "read-only"}
                         for c in cfg.calendars] or [{"configured": False, "note": "no calendar configured"}],
            "photos": {"configured": cfg.photovault.enabled, "base_url": cfg.photovault.base_url if cfg.photovault.enabled else None},
        }

    # ---- email ----
    def search_email(self, query: str, accounts: list[str] | None = None, limit: int = 10) -> tuple[list[EmailSummary], list[str]]:
        results, notes = [], []
        provs = self.email_providers()
        if not self.s.connectors.email:
            return [], ["Email is not configured."]
        for a in self.s.connectors.email:
            if accounts and a.name not in accounts:
                continue
            p = provs.get(a.name)
            if p is None:
                notes.append(f"Email account '{a.name}' has no stored credentials (see USER ACTION in the docs).")
                continue
            try:
                results += p.search(query, limit)
            except Exception as e:  # noqa: BLE001 - one broken account must not break search
                notes.append(f"Email account '{a.name}' unavailable: {type(e).__name__}")
                log.warning("email search failed", extra={"account": a.name, "error_type": type(e).__name__})
        results.sort(key=lambda m: m.date.timestamp() if m.date else 0, reverse=True)
        return results[:limit], notes

    def get_email(self, account: str, uid: str, mailbox: str | None = None) -> EmailMessage:
        p = self.email_providers().get(account)
        if p is None:
            raise KeyError(f"email account '{account}' is not available")
        return p.get(uid, mailbox)

    def capture_email(self, repo: SourceRepository, account: str, uid: str, user_context: str | None = None, mailbox: str | None = None,
                      include_attachments: bool = True) -> dict:
        """Selective durable capture of ONE message (raw .eml original). The mailbox itself is never modified."""
        m = self.get_email(account, uid, mailbox)
        tmp = self.s.temp_dir / f"{uuid.uuid4().hex}.eml"
        self.s.temp_dir.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(m.raw)
        try:
            res = repo.capture_file(tmp, title=m.subject or "(no subject)", original_location=f"email:{account}:{m.message_id or uid}",
                                    user_context=user_context, channel="email", filename=f"{safe_name(m.subject or 'email')}.eml", hint=None)
        finally:
            tmp.unlink(missing_ok=True)
        out = {"source_id": res.source_id, "duplicate": res.duplicate, "attachments": []}
        if include_attachments and not res.duplicate:
            import email as _email
            from email import policy
            msg = _email.message_from_bytes(m.raw, policy=policy.default)
            for part in msg.iter_attachments():
                name = part.get_filename() or ""
                if name.lower().endswith(ATTACHMENT_OK):
                    t = self.s.temp_dir / f"{uuid.uuid4().hex}-{safe_name(name)}"
                    t.write_bytes(part.get_payload(decode=True) or b"")
                    try:
                        a = repo.capture_file(t, title=name, original_location=f"email:{account}:{m.message_id or uid}#{name}",
                                              user_context=f"Attachment of email '{m.subject}'", channel="email", filename=safe_name(name))
                        out["attachments"].append({"filename": name, "source_id": a.source_id})
                    finally:
                        t.unlink(missing_ok=True)
        return out

    # ---- forwarding inbox: anything you forward into the watched label/folder is saved ----
    def _poll_state(self) -> dict:
        p = self.s.data_dir / "mail_poll.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def _save_poll_state(self, st: dict) -> None:
        p = self.s.data_dir / "mail_poll.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st, indent=1))

    @staticmethod
    def screen(m: EmailMessage, allowed: list[str], require_auth: bool, accept_other: bool = False) -> str | None:
        """Why a forwarded message must NOT be saved (None = fine). Fail-closed: spam and spoofed mail never get in."""
        import email as _email
        from email import policy
        from email.utils import parseaddr

        addr = parseaddr(m.sender)[1].lower()
        if addr not in {a.lower() for a in allowed}:
            if accept_other:
                return None          # not you: it is only here because you moved it into the folder yourself (filters only match YOUR addresses)
            return f"sender {addr or 'unknown'} is not on your allowed list"
        if require_auth:
            parsed = _email.message_from_bytes(m.raw, policy=policy.default)
            if not (parsed.get_all("Received") or parsed.get_all("Authentication-Results")):
                return None          # no mail server ever touched it: composed or saved inside your own mailbox, so there is nothing to spoof (outside mail always carries Received headers)
            hdrs = parsed.get_all("Authentication-Results") or []
            res = " ".join(str(h) for h in hdrs).lower()
            if not ("dmarc=pass" in res or ("spf=pass" in res and "dkim=pass" in res)):
                return "the sender could not be verified (anti-spoofing check did not pass)"
        return None

    def poll_forwarded(self, repo: SourceRepository, limit: int = 50) -> dict:
        """Read-only: fetch new messages from each account's capture_mailbox and save each as an email source (raw .eml + attachments)."""
        st = self._poll_state()
        report: dict = {"accounts": {}}
        provs = self.email_providers()
        for a in self.s.connectors.email:
            if not a.capture_mailbox:
                continue
            key = f"{a.name}:{a.capture_mailbox}"
            entry = st.setdefault(key, {"last_uid": 0})
            p = provs.get(a.name)
            if not a.allowed_senders:
                entry["error"] = "allowed_senders is empty: refusing to read the forwarding mailbox until you list your own address(es)"
                report["accounts"][a.name] = {"error": entry["error"]}
                self._save_poll_state(st)
                continue
            if p is None:
                entry["error"] = "no stored credentials"
                report["accounts"][a.name] = {"error": entry["error"]}
                continue
            try:
                msgs = p.list_since(a.capture_mailbox, entry["last_uid"], limit)
                saved = dups = rejected = 0
                for m in msgs:
                    why_not = self.screen(m, a.allowed_senders, a.require_authentication, a.accept_other_senders)
                    if why_not:
                        rejected += 1
                        entry.setdefault("rejected", []).append({"uid": m.uid, "from": m.sender[:80], "subject": m.subject[:80], "reason": why_not})
                        entry["rejected"] = entry["rejected"][-20:]
                    else:
                        r = self._capture_message(repo, m, "email-forward", f"Forwarded to my Second Brain ({m.subject[:60]})")
                        saved += not r["duplicate"]
                        dups += r["duplicate"]
                    entry["last_uid"] = max(entry["last_uid"], int(m.uid))          # only advance after the message is safely handled
                entry.pop("error", None)
                entry["last_ok"] = datetime.now().astimezone().isoformat(timespec="seconds")
                report["accounts"][a.name] = {"new": saved, "duplicates": dups, **({"rejected": rejected} if rejected else {})}
            except Exception as e:  # noqa: BLE001 - recorded, retried next time, never loses the cursor
                entry["error"] = f"{type(e).__name__}: {str(e)[:120]}"
                report["accounts"][a.name] = {"error": entry["error"]}
            self._save_poll_state(st)
        return report

    def _capture_message(self, repo: SourceRepository, m: EmailMessage, channel: str, context: str | None) -> dict:
        tmp = self.s.temp_dir / f"{uuid.uuid4().hex}.eml"
        self.s.temp_dir.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(m.raw)
        try:
            res = repo.capture_file(tmp, title=m.subject or "(no subject)", original_location=f"email:{m.account}:{m.message_id or m.uid}",
                                    user_context=context, channel=channel, filename=f"{safe_name(m.subject or 'email')}.eml")
        finally:
            tmp.unlink(missing_ok=True)
        out = {"source_id": res.source_id, "duplicate": res.duplicate}
        if not res.duplicate:
            import email as _email
            from email import policy
            msg = _email.message_from_bytes(m.raw, policy=policy.default)
            for part in msg.iter_attachments():
                name = part.get_filename() or ""
                if name.lower().endswith(ATTACHMENT_OK):
                    t = self.s.temp_dir / f"{uuid.uuid4().hex}-{safe_name(name)}"
                    t.write_bytes(part.get_payload(decode=True) or b"")
                    try:
                        repo.capture_file(t, title=name, original_location=f"email:{m.account}:{m.message_id or m.uid}#{name}",
                                          user_context=f"Attachment of email '{m.subject}'", channel=channel, filename=safe_name(name))
                    finally:
                        t.unlink(missing_ok=True)
        return out

    # ---- calendar ----
    def events(self, start: datetime | date, end: datetime | date) -> tuple[list[CalendarEvent], list[str]]:
        out, notes = [], []
        if not self.s.connectors.calendars:
            return [], ["No calendar is configured."]
        cals = self.calendars()
        if not cals:
            notes.append("A calendar is configured but has no stored feed URL/credentials.")
        for c in cals:
            try:
                out += c.events(start, end)
            except Exception as e:  # noqa: BLE001
                notes.append(f"Calendar '{c.name}' unavailable: {type(e).__name__}")
        return out, notes

    def today(self) -> dict:
        now = datetime.now().astimezone()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        ev, notes = self.events(start, start + timedelta(days=1))
        return {"available": not any("No calendar" in n for n in notes), "events": [e.model_dump(mode="json") for e in ev], "notes": notes}

    def upcoming(self, days: int = 7) -> dict:
        now = datetime.now().astimezone()
        ev, notes = self.events(now, now + timedelta(days=days))
        return {"events": [e.model_dump(mode="json") for e in ev], "notes": notes}

    def capture_event(self, repo: SourceRepository, ev: CalendarEvent, user_context: str | None = None) -> dict:
        text = (f"# {ev.title}\n\n- When: {ev.start}" + (f" – {ev.end}" if ev.end else "") + f"\n- Calendar: {ev.calendar}\n"
                + (f"- Where: {ev.location}\n" if ev.location else "") + (f"\n{ev.description}\n" if ev.description else ""))
        r = repo.capture_text(text, title=f"Event: {ev.title}", original_location=f"calendar:{ev.calendar}:{ev.uid}", user_context=user_context, channel="calendar")
        return {"source_id": r.source_id, "duplicate": r.duplicate}

    # ---- photos ----
    def search_photos(self, query: str, limit: int = 10) -> dict:
        if self.photos is None:
            return {"available": False, "note": "PhotoVault integration is not configured.", "photos": []}
        return self.photos.search(query, limit)

    # ---- live search as evidence ----
    def live_search(self, query: str, scopes: list[str], notes: list[str] | None = None) -> list[EvidenceItem]:
        notes = notes if notes is not None else []
        want = set(scopes)
        everything = "everything" in want
        out: list[EvidenceItem] = []
        if everything or "email" in want:
            msgs, n = self.search_email(query, limit=5)
            notes += n
            for m in msgs:
                out.append(EvidenceItem(id="", kind="email", scope="email", title=m.subject,
                                        text=f"Email '{m.subject}' from {m.sender} on {m.date.date() if m.date else '?'}: {m.snippet}",
                                        sources=[SourceRef(source_id=f"email:{m.account}:{m.uid}", title=m.subject, locator=m.mailbox,
                                                           captured_at=m.date.isoformat() if m.date else None)],
                                        signals={"live": True, "account": m.account, "uid": m.uid}))
        if everything or ("brain" in want and CALENDAR_INTENT.search(query)) or "calendar" in want:
            now = datetime.now().astimezone()
            ev, n = self.events(now - timedelta(days=1), now + timedelta(days=60))
            notes += [x for x in n if "No calendar" not in x]
            qwords = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 3]
            for e in ev[:25]:
                hay = f"{e.title} {e.location or ''}".lower()
                if CALENDAR_INTENT.search(query) or any(w in hay for w in qwords):
                    out.append(EvidenceItem(id="", kind="calendar", scope="brain", title=e.title,
                                            text=f"Calendar event '{e.title}' on {e.start}" + (f" at {e.location}" if e.location else ""),
                                            sources=[SourceRef(source_id=f"calendar:{e.calendar}:{e.uid}", title=e.title)], signals={"live": True}))
        if everything or "photos" in want:
            r = self.search_photos(query, 5)
            for p in r.get("photos", []):
                out.append(EvidenceItem(id="", kind="photo", scope="photos", title=p.get("title") or p.get("filename", "photo"),
                                        text=p.get("description") or f"Photo {p.get('filename')}", sources=[SourceRef(source_id=f"photovault:{p['id']}", title=p.get("title"))],
                                        signals={"live": True}))
            if not r.get("available", True):
                notes.append(r.get("note", "Photos unavailable."))
        return out
