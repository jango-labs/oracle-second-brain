"""Read-only IMAP adapter (Gmail and Yahoo with app passwords). Cannot send, move, delete, flag or mark-as-read:
the mailbox is opened with SELECT ... READ-ONLY, content is fetched with BODY.PEEK, and every mutating IMAP command is blocked."""
from __future__ import annotations

import email
import imaplib
import re
from email import policy
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from .models import EmailAttachment, EmailMessage, EmailSummary

HOSTS = {"gmail": "imap.gmail.com", "yahoo": "imap.mail.yahoo.com"}
GMAIL_ALL_MAIL = "[Gmail]/All Mail"
BLOCKED = {"store", "copy", "move", "expunge", "append", "delete", "create", "rename", "subscribe", "unsubscribe", "setflags",
           "uid_store", "uid_copy", "uid_move", "idle"}
ALLOWED_UID = {"search", "fetch"}


class ReadOnlyViolation(RuntimeError):
    pass


class ReadOnlyIMAP:
    """Wraps imaplib: an allow-list, not a block-list, for what can be sent to the server."""

    def __init__(self, conn):
        self._c = conn

    def login(self, user: str, password: str):
        return self._c.login(user, password)

    def select(self, mailbox: str):
        return self._c.select(f'"{mailbox}"', readonly=True)

    def uid(self, command: str, *args):
        if command.lower() not in ALLOWED_UID:
            raise ReadOnlyViolation(f"IMAP UID {command} is not permitted (read-only connector)")
        if command.lower() == "fetch" and any(re.search(r"BODY\[", str(a), re.I) and "PEEK" not in str(a).upper() for a in args):
            raise ReadOnlyViolation("FETCH must use BODY.PEEK so messages are not marked as read")
        return self._c.uid(command, *args)

    def logout(self):
        try:
            return self._c.logout()
        except Exception:  # noqa: BLE001
            return None

    def __getattr__(self, name):
        raise ReadOnlyViolation(f"IMAP operation '{name}' is not permitted (read-only connector)")


def _hdr(v) -> str:
    try:
        return str(make_header(decode_header(v or ""))).strip()
    except Exception:  # noqa: BLE001
        return str(v or "")


def _text_of(msg: email.message.EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    content = part.get_content()
    if part.get_content_type() == "text/html":
        content = BeautifulSoup(content, "lxml").get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", content).strip()


def parse_message(account: str, mailbox: str, uid: str, raw: bytes) -> EmailMessage:
    msg = email.message_from_bytes(raw, policy=policy.default)
    atts = [EmailAttachment(filename=p.get_filename() or "attachment", content_type=p.get_content_type(), size=len(p.get_payload(decode=True) or b""))
            for p in msg.iter_attachments()]
    try:
        d = parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
    except (TypeError, ValueError):
        d = None
    body = _text_of(msg)
    return EmailMessage(account=account, uid=uid, mailbox=mailbox, message_id=_hdr(msg["Message-ID"]) or None, subject=_hdr(msg["Subject"]),
                        sender=_hdr(msg["From"]), to=_hdr(msg["To"]), date=d, snippet=body[:300].replace("\n", " "), has_attachments=bool(atts),
                        body=body, attachments=atts, raw=raw)


class ImapEmailProvider:
    def __init__(self, name: str, provider: str, user: str, password: str, host: str | None = None, port: int = 993,
                 mailboxes: list[str] | None = None, imap_factory=None):
        self.name, self.provider, self.user = name, provider, user
        self._password = password
        self.host = host or HOSTS.get(provider) or ""
        self.port = port
        self.mailboxes = mailboxes or (["INBOX"] if provider != "gmail" else [GMAIL_ALL_MAIL])
        self._factory = imap_factory or (lambda: imaplib.IMAP4_SSL(self.host, self.port, timeout=20))

    def _connect(self) -> ReadOnlyIMAP:
        c = ReadOnlyIMAP(self._factory())
        c.login(self.user, self._password)
        return c

    def search(self, query: str, limit: int = 10, mailbox: str | None = None) -> list[EmailSummary]:
        c = self._connect()
        out: list[EmailSummary] = []
        try:
            for mb in ([mailbox] if mailbox else self.mailboxes):
                typ, _ = c.select(mb)
                if typ != "OK":
                    continue
                q = query.replace('"', "")
                if self.provider == "gmail":
                    typ, data = c.uid("search", "CHARSET", "UTF-8", "X-GM-RAW", f'"{q}"')
                else:
                    typ, data = c.uid("search", "CHARSET", "UTF-8", "TEXT", f'"{q}"')
                if typ != "OK" or not data or not data[0]:
                    continue
                uids = data[0].split()[-limit:][::-1]
                for u in uids:
                    typ, md = c.uid("fetch", u, "(BODY.PEEK[])")
                    if typ == "OK" and md and md[0]:
                        raw = md[0][1]
                        m = parse_message(self.name, mb, u.decode(), raw)
                        m.raw = b""
                        out.append(EmailSummary(**m.model_dump(exclude={"body", "attachments", "raw"})))
        finally:
            c.logout()
        out.sort(key=lambda m: m.date.timestamp() if m.date else 0, reverse=True)
        return out[:limit]

    def get(self, uid: str, mailbox: str | None = None) -> EmailMessage:
        mb = mailbox or self.mailboxes[0]
        c = self._connect()
        try:
            c.select(mb)
            typ, md = c.uid("fetch", uid.encode() if isinstance(uid, str) else uid, "(BODY.PEEK[])")
            if typ != "OK" or not md or not md[0]:
                raise KeyError(f"message {uid} not found")
            return parse_message(self.name, mb, str(uid), md[0][1])
        finally:
            c.logout()


    def list_since(self, mailbox: str, after_uid: int = 0, limit: int = 50) -> list[EmailMessage]:
        """Messages in `mailbox` with a UID greater than after_uid, oldest first (read-only, nothing is marked read or moved)."""
        c = self._connect()
        out: list[EmailMessage] = []
        try:
            typ, _ = c.select(mailbox)
            if typ != "OK":
                raise KeyError(f"mailbox/label '{mailbox}' not found")
            typ, data = c.uid("search", "UID", f"{after_uid + 1}:*") if after_uid else c.uid("search", "ALL")
            if typ != "OK" or not data or not data[0]:
                return []
            uids = sorted(int(u) for u in data[0].split() if int(u) > after_uid)[:limit]     # `n:*` always returns the last message: filter
            for u in uids:
                typ, md = c.uid("fetch", str(u).encode(), "(BODY.PEEK[])")
                if typ == "OK" and md and md[0]:
                    out.append(parse_message(self.name, mailbox, str(u), md[0][1]))
        finally:
            c.logout()
        return out
