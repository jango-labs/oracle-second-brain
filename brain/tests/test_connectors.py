import json
import email.message
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from jangobrain.api.app import create_app
from jangobrain.auth import ensure_tokens, token_name
from jangobrain.config import CalendarSource, EmailAccount
from jangobrain.connectors.calendar_ics import IcsCalendar
from jangobrain.connectors.hub import Connectors
from jangobrain.connectors.imap_email import ImapEmailProvider, ReadOnlyIMAP, ReadOnlyViolation
from jangobrain.secrets import MemorySecretStore
from jangobrain.sources import SourceRepository
from jangobrain.worker.runner import Worker

from .docs_fixtures import make_pdf


def make_mail(subject, body, sender="Hotel Aurora <res@aurora.example>", attach=None, date="Mon, 05 Oct 2026 09:00:00 +0000", auth=None, received=False):
    m = email.message.EmailMessage()
    if received:
        m["Received"] = "from mail.example by mta.example; Mon, 05 Oct 2026 09:00:00 +0000"       # delivered over the network (mail created inside the mailbox has none)
    if auth:
        m["Authentication-Results"] = auth
    m["Subject"], m["From"], m["To"], m["Date"], m["Message-ID"] = subject, sender, "me@example.com", date, f"<{abs(hash(subject))}@x>"
    m.set_content(body)
    if attach:
        m.add_attachment(attach[1], maintype="application", subtype="pdf", filename=attach[0])
    return m.as_bytes()


class FakeImap:
    """Records every command sent so tests can prove the connector is read-only."""
    log: list = []

    def __init__(self, messages):
        self.messages = messages

    def login(self, u, p):
        self.log.append(("LOGIN", u))
        return "OK", []

    def select(self, mailbox, readonly=False):
        self.log.append(("SELECT", mailbox, readonly))
        return "OK", [b"1"]

    def uid(self, command, *args):
        self.log.append(("UID", command.upper(), *args))
        if command.lower() == "search":
            q = args[-1].strip('"').lower()
            hits = [str(i).encode() for i, raw in self.messages.items() if q.split()[0] in raw.decode(errors="ignore").lower()]
            return "OK", [b" ".join(hits)]
        if command.lower() == "fetch":
            return "OK", [(b"1 (BODY[] {n}", self.messages[int(args[0])]), b")"]
        raise AssertionError(f"unexpected {command}")

    def logout(self):
        self.log.append(("LOGOUT",))
        return "BYE", []

    # anything below would be a write; the wrapper must make these unreachable
    def store(self, *a):
        raise AssertionError("STORE reached the server")

    def expunge(self):
        raise AssertionError("EXPUNGE reached the server")


@pytest.fixture
def imap_log():
    FakeImap.log = []
    return FakeImap.log


def provider(msgs, name="gmail-main", kind="gmail"):
    return ImapEmailProvider(name, kind, "me@example.com", "app-password", imap_factory=lambda: FakeImap(msgs))


MAILS = {1: make_mail("Your Lisbon hotel booking", "Hotel Aurora confirms your stay 12-15 March 2027. Reservation 88231."),
         2: make_mail("Newsletter", "Weekly wildlife photography tips"),
         3: make_mail("Warranty card", "Your lens warranty is attached.", sender="Lens Co <w@lens.example>", date="Tue, 06 Oct 2026 10:00:00 +0000",
                      attach=("warranty.pdf", make_pdf.__module__ and b"%PDF-1.4 not a real pdf"))}


# ---------- read-only guarantees ----------
def test_search_uses_readonly_select_and_peek_only(imap_log):
    res = provider(MAILS).search("lisbon", limit=5)
    assert [m.subject for m in res] == ["Your Lisbon hotel booking"] and res[0].sender.startswith("Hotel Aurora")
    cmds = {c[0] if c[0] != "UID" else f"UID {c[1]}" for c in imap_log}
    assert cmds <= {"LOGIN", "SELECT", "UID SEARCH", "UID FETCH", "LOGOUT"}
    assert all(c[2] is True for c in imap_log if c[0] == "SELECT")                      # EXAMINE-style, never writable
    assert all("PEEK" in c[3] for c in imap_log if c[:2] == ("UID", "FETCH"))             # never marks mail as read


@pytest.mark.parametrize("op", ["store", "expunge", "copy", "append", "delete", "move", "create", "rename"])
def test_every_mutating_imap_command_is_blocked(op):
    c = ReadOnlyIMAP(FakeImap(MAILS))
    with pytest.raises(ReadOnlyViolation):
        getattr(c, op)("x")


def test_uid_store_and_unpeeked_fetch_are_blocked():
    c = ReadOnlyIMAP(FakeImap(MAILS))
    for cmd, args in (("store", (b"1", "+FLAGS", "(\\Deleted)")), ("copy", (b"1", "Trash")), ("move", (b"1", "Trash")), ("fetch", (b"1", "(BODY[])"))):
        with pytest.raises(ReadOnlyViolation):
            c.uid(cmd, *args)
    c.uid("fetch", b"1", "(BODY.PEEK[])")


def test_get_message_parses_body_and_attachments(imap_log):
    m = provider(MAILS).get("3")
    assert m.subject == "Warranty card" and m.has_attachments and m.attachments[0].filename == "warranty.pdf" and "warranty is attached" in m.body


# ---------- hub: capture is explicit, selective, immutable ----------
@pytest.fixture
def hub(settings):
    settings.connectors.email = [EmailAccount(name="gmail-main", provider="gmail", user="me@example.com"),
                                 EmailAccount(name="yahoo-main", provider="yahoo", user="me@yahoo.com")]
    store = MemorySecretStore()
    store.set("email_password_gmail-main", "pw")                                           # yahoo has no credential stored
    return Connectors(settings, store, email_factory=lambda a: provider(MAILS, a.name, a.provider) if store.get(f"email_password_{a.name}") else None)


def test_search_degrades_gracefully_per_account(hub):
    res, notes = hub.search_email("lisbon")
    assert len(res) == 1 and any("yahoo-main" in n and "no stored credentials" in n for n in notes)
    broken = Connectors(hub.s, hub.secrets, email_factory=lambda a: type("P", (), {"search": lambda self, q, n: (_ for _ in ()).throw(TimeoutError("x"))})())
    r2, n2 = broken.search_email("x")
    assert r2 == [] and len(n2) == 2 and all("unavailable" in n for n in n2)


def test_unconfigured_email_says_so(settings):
    c = Connectors(settings, MemorySecretStore())
    assert c.search_email("x") == ([], ["Email is not configured."])
    assert c.live_search("x", ["everything"])[:0] == [] and c.status()["email"][0]["configured"] is False


def test_capture_email_creates_eml_source_and_attachments_and_processes(hub, settings, conn):
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    out = hub.capture_email(repo, "gmail-main", "3", user_context="warranty for the 600mm")
    row = repo.get(out["source_id"])
    assert row["category"] == "email" and row["source_type"] == "email" and row["original_location"].startswith("email:gmail-main:")
    assert row["user_context"] == "warranty for the 600mm" and out["attachments"][0]["filename"] == "warranty.pdf"
    settings.worker.retry_backoff_seconds = 0
    w = Worker(settings)
    while w.process_one(conn):
        pass
    from jangobrain.ingest.pipeline import load_normalized
    doc = load_normalized(settings, out["source_id"])
    assert doc.author.startswith("Lens Co") and any("warranty is attached" in s.text for s in doc.segments)
    assert hub.capture_email(repo, "gmail-main", "3")["duplicate"] is True                 # no duplicate knowledge


def test_mailbox_is_never_modified_by_capture(hub, settings, conn, imap_log):
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    hub.capture_email(repo, "gmail-main", "1")
    assert not [c for c in imap_log if c[0] not in ("LOGIN", "SELECT", "UID", "LOGOUT")]


# ---------- calendar ----------
def ics(day):
    d = day.strftime("%Y%m%d")
    return f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:dentist-1
DTSTART;TZID=America/New_York:{d}T150000
DTEND;TZID=America/New_York:{d}T160000
SUMMARY:Dentist appointment
LOCATION:Main Street Dental
END:VEVENT
BEGIN:VEVENT
UID:standup
DTSTART;TZID=America/New_York:{d}T090000
DTEND;TZID=America/New_York:{d}T091500
RRULE:FREQ=DAILY;COUNT=3
SUMMARY:Standup
END:VEVENT
BEGIN:VEVENT
UID:trip
DTSTART;VALUE=DATE:{(day + timedelta(days=20)).strftime('%Y%m%d')}
DTEND;VALUE=DATE:{(day + timedelta(days=23)).strftime('%Y%m%d')}
SUMMARY:Marsh weekend
END:VEVENT
END:VCALENDAR
"""


def test_ics_calendar_reads_recurring_and_all_day_events():
    cal = IcsCalendar("home", text=ics(datetime.now()))
    now = datetime.now().astimezone()
    evs = cal.events(now.replace(hour=0, minute=0), now + timedelta(days=30))
    titles = [e.title for e in evs]
    assert titles.count("Standup") == 3 and "Dentist appointment" in titles
    assert next(e for e in evs if e.title == "Marsh weekend").all_day
    assert [e.title for e in cal.search("dental")] == ["Dentist appointment"]


def test_calendar_hub_today_upcoming_and_graceful_when_missing(settings):
    store = MemorySecretStore()
    c0 = Connectors(settings, store)
    assert c0.today()["available"] is False
    settings.connectors.calendars = [CalendarSource(name="home", kind="ics_url")]
    assert any("no stored feed" in n for n in Connectors(settings, store).today()["notes"])
    c = Connectors(settings, store, calendar_factory=lambda cal: IcsCalendar("home", text=ics(datetime.now())))
    assert {e["title"] for e in c.today()["events"]} >= {"Dentist appointment"}
    assert any(e["title"] == "Marsh weekend" for e in c.upcoming(days=30)["events"])


def test_calendar_is_read_only_by_construction():
    assert not [m for m in dir(IcsCalendar) if m.startswith(("create", "update", "delete", "add", "write", "put", "save"))]
    assert not [m for m in dir(ImapEmailProvider) if m.startswith(("send", "delete", "move", "store", "flag", "mark"))]


# ---------- live search as evidence + API ----------
@pytest.fixture
def api(settings, conn, hub):
    store = MemorySecretStore()
    ensure_tokens(store)
    app = create_app(settings, store)
    app.state.connectors = hub
    with TestClient(app) as c:
        c.headers.update({"Authorization": f"Bearer {store.get(token_name('read'))}"})
        c.admin = {"Authorization": f"Bearer {store.get(token_name('admin'))}"}
        yield c


def test_live_email_results_become_evidence_without_entering_the_vault(api, settings, conn):
    r = api.post("/v1/search", json={"query": "lisbon hotel", "scopes": ["email"]}).json()
    e = [x for x in r["evidence"] if x["kind"] == "email"]
    assert e and e[0]["scope"] == "email" and e[0]["sources"][0]["source_id"].startswith("email:gmail-main:") and e[0]["signals"]["live"]
    assert any("yahoo-main" in n for n in r["connector_notes"])
    assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0                   # live search stores nothing


def test_brain_scope_does_not_touch_mail(api, imap_log):
    api.post("/v1/search", json={"query": "lisbon hotel", "scopes": ["brain"]})
    assert imap_log == []


def test_email_endpoints(api):
    assert api.get("/v1/connectors/status").json()["email"][0]["credentials"] is True
    s = api.get("/v1/email/search?q=lisbon").json()
    assert s["mode"] == "read-only" and s["results"][0]["subject"] == "Your Lisbon hotel booking"
    assert "Reservation 88231" in api.get("/v1/email/gmail-main/1").json()["body"]
    assert api.get("/v1/email/nobody/1").status_code == 404
    assert api.post("/v1/email/capture", json={"account": "gmail-main", "uid": "1"}).status_code == 403          # read token cannot capture
    assert api.post("/v1/email/capture", json={"account": "gmail-main", "uid": "1", "user_context": "trip"}, headers=api.admin).status_code == 200


# ---------- forwarding mailbox ----------
class ListingImap(FakeImap):
    """FakeImap that supports UID SEARCH by UID range, like a real server (`n:*` always includes the last message)."""
    def uid(self, command, *args):
        if command.lower() == "search" and args and args[0] in ("ALL", "UID"):
            self.log.append(("UID", "SEARCH", *args))
            uids = sorted(self.messages)
            if args[0] == "UID":
                lo = int(args[1].split(":")[0])
                uids = [u for u in uids if u >= lo] or uids[-1:]
            return "OK", [b" ".join(str(u).encode() for u in uids)]
        return super().uid(command, *args)


def poll_hub(settings, msgs, **acct):
    acct.setdefault("allowed_senders", ["me@example.com"])
    acct.setdefault("require_authentication", False)       # the older tests use plain fixtures without Authentication-Results
    settings.connectors.email = [EmailAccount(name="gmail-main", provider="gmail", user="me@example.com", capture_mailbox="SecondBrain", **acct)]
    store = MemorySecretStore()
    store.set("email_password_gmail-main", "pw")
    return Connectors(settings, store, email_factory=lambda a: ImapEmailProvider(a.name, a.provider, a.user, "pw", imap_factory=lambda: ListingImap(msgs)))


def test_forwarded_emails_are_saved_once_and_only_new_ones_after(settings, conn, imap_log):
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    me = "Jango <me@example.com>"
    msgs = {1: make_mail("Fwd: Cabo flight", "---------- Forwarded message ---------\nFlight booked ref CAB123", sender=me),
            2: make_mail("Fwd: Nashville hotel", "---------- Forwarded message ---------\nHotel booked", sender=me)}
    hub = poll_hub(settings, msgs)
    r = hub.poll_forwarded(repo)
    assert r["accounts"]["gmail-main"] == {"new": 2, "duplicates": 0}
    rows = conn.execute("SELECT title, capture_channel, original_location FROM sources ORDER BY title").fetchall()
    assert [x["capture_channel"] for x in rows] == ["email-forward"] * 2 and rows[0]["original_location"].startswith("email:gmail-main:")
    assert hub.poll_forwarded(repo)["accounts"]["gmail-main"] == {"new": 0, "duplicates": 0}          # nothing new: nothing saved
    msgs[3] = make_mail("Fwd: India flight", "---------- Forwarded message ---------\nIndia booked", sender=me)
    assert hub.poll_forwarded(repo)["accounts"]["gmail-main"] == {"new": 1, "duplicates": 0}
    assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 3
    assert not [c for c in imap_log if c[0] not in ("LOGIN", "SELECT", "UID", "LOGOUT")]               # read-only: no STORE/COPY/EXPUNGE
    assert all(c[2] is True for c in imap_log if c[0] == "SELECT") and all("PEEK" in c[3] for c in imap_log if c[:2] == ("UID", "FETCH"))


def test_polling_failure_keeps_the_cursor_and_is_retried_and_reported(settings, conn):
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    me = "me@example.com"
    msgs = {1: make_mail("Fwd: one", "body one", sender=me)}
    hub = poll_hub(settings, msgs)
    hub.poll_forwarded(repo)
    hub.email_providers = lambda: {"gmail-main": type("P", (), {"list_since": lambda self, *a, **k: (_ for _ in ()).throw(TimeoutError("nas down"))})()}
    r = hub.poll_forwarded(repo)
    assert "TimeoutError" in r["accounts"]["gmail-main"]["error"]
    from jangobrain.brain import health
    from jangobrain.knowledge.vault import Vault
    Vault.init(settings.vault_dir)
    assert "forward_inbox_error" in {i["code"] for i in health.compute(settings, conn, None, Vault(settings.vault_dir), check_services=False)["issues"]}
    del hub.email_providers
    msgs[2] = make_mail("Fwd: two", "body two", sender=me)
    assert hub.poll_forwarded(repo)["accounts"]["gmail-main"]["new"] == 1                                # recovers, nothing skipped


def test_poll_job_is_not_scheduled_unless_a_forwarding_mailbox_is_configured(settings, conn):
    from jangobrain.worker.runner import Worker
    w = Worker(settings)
    assert w.schedule(conn, "email.poll") is False
    settings.connectors.email = [EmailAccount(name="g", provider="gmail", user="x@gmail.com", capture_mailbox="SecondBrain")]
    assert w.schedule(conn, "email.poll") is True


GOOD_AUTH = "mta.yahoo.example; spf=pass smtp.mailfrom=me@example.com; dkim=pass header.i=@example.com; dmarc=pass(p=NONE) header.from=example.com"


def test_spam_and_spoofed_mail_in_the_forwarding_folder_is_never_saved(settings, conn):
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    msgs = {1: make_mail("WIN A PRIZE", "click here", sender="Prize Dept <spam@evil.example>", auth=GOOD_AUTH),       # not you
            2: make_mail("Fwd: Cabo flight", "booking", sender="Jango <me@example.com>", auth="mta.yahoo.example; spf=fail; dkim=none; dmarc=fail"),   # spoofing you
            3: make_mail("Fwd: Cabo flight", "booking ref CAB123", sender="Jango <me@example.com>", received=True)   # delivered, but no verdict header at all
            }
    hub = poll_hub(settings, msgs, require_authentication=True)
    r = hub.poll_forwarded(repo)["accounts"]["gmail-main"]
    assert r == {"new": 0, "duplicates": 0, "rejected": 3} and conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
    rej = json.loads((settings.data_dir / "mail_poll.json").read_text())["gmail-main:SecondBrain"]["rejected"]
    assert {x["reason"].split(" ")[0] for x in rej} == {"sender", "the"} and rej[0]["subject"] == "WIN A PRIZE"
    msgs[4] = make_mail("Fwd: Boston hotel", "Hotel booked", sender="Jango <me@example.com>", auth=GOOD_AUTH)
    assert hub.poll_forwarded(repo)["accounts"]["gmail-main"] == {"new": 1, "duplicates": 0}                           # the genuine forward gets in
    from jangobrain.brain import health
    from jangobrain.knowledge.vault import Vault
    Vault.init(settings.vault_dir)
    codes = {i["code"] for i in health.compute(settings, conn, None, Vault(settings.vault_dir), check_services=False)["issues"]}
    assert "forward_inbox_rejected" in codes


def test_forwarding_mailbox_refuses_to_run_without_an_allowed_sender_list(settings, conn):
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    hub = poll_hub(settings, {1: make_mail("x", "y", sender="me@example.com")}, allowed_senders=[])
    r = hub.poll_forwarded(repo)["accounts"]["gmail-main"]
    assert "allowed_senders is empty" in r["error"] and conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0


def test_mail_you_moved_in_by_hand_is_saved_but_spoofs_of_your_own_address_are_still_rejected(settings, conn):
    repo = SourceRepository(settings, conn)
    repo.ensure_dirs()
    msgs = {1: make_mail("Alex Final Documents", "Your itinerary documents", sender="Agent <agent@travel.example>"),                       # moved by you
            2: make_mail("Fwd: Cabo", "booking", sender="Jango <me@example.com>", auth="mta; spf=fail; dkim=none; dmarc=fail"),                  # pretends to be you
            3: make_mail("Fwd: Boston", "booking", sender="Jango <me@example.com>", auth=GOOD_AUTH)}                                           # genuinely you
    hub = poll_hub(settings, msgs, require_authentication=True, accept_other_senders=True)
    assert hub.poll_forwarded(repo)["accounts"]["gmail-main"] == {"new": 2, "duplicates": 0, "rejected": 1}
    titles = {r["title"] for r in conn.execute("SELECT title FROM sources")}
    assert titles == {"Alex Final Documents", "Fwd: Boston"}


def test_mail_created_inside_your_own_mailbox_is_trusted_but_delivered_mail_must_authenticate():
    from jangobrain.connectors.models import EmailMessage as EM
    allowed = ["me@example.com"]

    def msg(raw_headers: str):
        raw = (raw_headers + "From: Me <me@example.com>\r\nTo: me@example.com\r\nSubject: s\r\n\r\nbody").encode()
        return EM(uid="1", account="a", folder="f", sender="Me <me@example.com>", subject="s", date=None, snippet="", message_id="<1@x>", raw=raw)
    assert Connectors.screen(msg(""), allowed, True) is None                                       # saved/composed in the mailbox: no server headers at all
    assert Connectors.screen(msg("Received: from evil.example by mta; Mon, 05 Oct 2026\r\n"), allowed, True) is not None      # delivered, no authentication results
    assert Connectors.screen(msg("Received: from x by mta\r\nAuthentication-Results: mta; spf=fail; dkim=none; dmarc=fail\r\n"), allowed, True) is not None
    assert Connectors.screen(msg("Received: from x by mta\r\nAuthentication-Results: mta; dmarc=pass\r\n"), allowed, True) is None
