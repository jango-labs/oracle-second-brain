# Email and calendar connectors (read-only)

Architecture: provider adapters behind one normalized hub (`connectors/hub.py`). Live search returns **evidence** (never copied into the vault);
durable capture is explicit, one item at a time (`POST /v1/email/capture`, `/v1/calendar/capture`). Nothing is ever sent, moved, deleted, flagged,
marked read, created or modified.

## Email (Gmail, Yahoo): IMAP, read-only by construction
* Opens the mailbox with a **read-only SELECT**, fetches with **BODY.PEEK** (does not mark mail as read) and uses an allow-list wrapper that raises on any other IMAP command (STORE, COPY, MOVE, EXPUNGE, APPEND, DELETE...). Tests prove no mutating command can reach the server.
* Gmail searches the *All Mail* folder with Gmail's search syntax (`X-GM-RAW`); Yahoo uses IMAP `TEXT` over INBOX (configure `mailboxes` to widen).
* Capture of a message stores the raw `.eml` as an immutable source (category `email`) plus supported attachments (PDF/DOCX/PPTX/XLSX/TXT/images) as linked sources, then runs normal processing.
* Whole mailboxes are never mirrored.

### USER ACTION REQUIRED to enable email (cannot be done for you)
1. Gmail: Google Account -> Security -> 2-Step Verification on -> **App passwords** -> create one ("Jango Brain"). Yahoo: Account Security -> **Generate app password**.
2. `jangobrain secret set email_password_gmail-main` (paste the app password into the hidden prompt) - and/or `email_password_yahoo-main`.
3. Add the account(s) to `~/JangoAI/config/brain.yaml` under `connectors.email` (see CONFIGURATION.md), restart `brain-api`.
4. `jangobrain connectors test` -> then in Jango AI use the **Email** or **Everything** filter. Revoke the app password at any time from the provider.
(OAuth was deliberately not used: it needs a registered Google Cloud app. App passwords + IMAP work for both providers with no cloud project.)

## Calendar: ICS feeds (Google, iCloud, Yahoo, files), read-only
`connectors.calendars` entries read an `.ics` **file**, or a **secret feed URL** stored in the Keychain (`jangobrain secret set calendar_url_<name>`): Google Calendar ->
Settings -> *Integrate calendar* -> **Secret address in iCal format**; iCloud -> share calendar -> Public Calendar link. Recurring events are expanded.
Used for Today's schedule, Upcoming, "what's on my calendar" questions (live evidence when the question has calendar intent or scope is Everything),
and selective capture of a significant event as a source. No event is created, changed or deleted; there is no write code path.
Note: the existing Personal AI Hub has its own calendar/email tooling; it was not touched, and the Brain's connectors are independent.

## Status
`jangobrain connectors status` / `jangobrain connectors test`; Jango AI Today shows "No calendar is connected" until configured. Unavailable or misconfigured
connectors degrade gracefully: results include a `connector_notes` message and the rest of the search still works.

---
# "Forward to my Second Brain" (forwarding mailbox)

Apple Mail does not let any app add an item to its Forward menu. The equivalent: **forward the email to a special address; the Brain watches the folder that address delivers to** (read-only) and saves everything that lands there.

* Brain side (built, tested): `connectors.email[].capture_mailbox` names a Gmail label / IMAP folder. Every 10 minutes the worker reads **new** messages there with BODY.PEEK (nothing is marked read, moved or deleted),
  saves each as an immutable `.eml` source (plus PDF/DOCX/image attachments), and processing proposes trips etc. as usual. The cursor only advances after a message is safely preserved; a failure is retried and shown in Brain Health.
* Not set up until you provide the mailbox + an app password (see below).

## Gmail setup (about 5 minutes; one time)
1. **Address**: use a plus-address of your own Gmail, e.g. `yourname+brain@gmail.com` (it lands in your normal inbox).
2. **Label + filter** (gmail.com in a browser): Settings -> Filters and Blocked Addresses -> Create a new filter -> To: `yourname+brain@gmail.com` -> Create filter -> tick **Apply the label: New label... "SecondBrain"**
   (optional: also **Skip the Inbox** so these don't clutter it). Create the filter.
3. **Contact**: on your iPhone/iMac create a contact named **Second Brain** with that address. Now "Forward" -> start typing "Second" -> tap the contact -> Send.
4. **App password** (Google Account -> Security -> 2-Step Verification -> App passwords): then on the Mac mini
   `jangobrain secret set email_password_gmail-main`.
5. Add to `~/JangoAI/config/brain.yaml`:
   ```yaml
   connectors:
     email:
       - {name: gmail-main, provider: gmail, user: yourname@gmail.com, capture_mailbox: SecondBrain}
   ```
6. `jangobrain service restart brain-api && jangobrain service restart brain-worker`, forward a test email, wait up to 10 minutes (or run `jangobrain connectors poll`).
Yahoo works the same with a folder instead of a label (create a filter that moves mail to a folder `SecondBrain`).

## Spam protection for the forwarding mailbox (Yahoo or any provider)
Three independent layers:
1. **The Brain reads ONLY the `SecondBrain` folder, never the inbox.** Spam lands in the inbox/spam folder and is never looked at. (Create a mail filter so only *your own* forwards go to that folder:
   Yahoo -> Settings -> More Settings -> Filters -> "From contains" your own address(es) -> Move to folder `SecondBrain`.)
2. **Allow-list (required)**: `allowed_senders: [you@gmail.com, ...]`. Anything in the folder from another address is **not saved**. With an empty list the Brain refuses to read the folder at all.
3. **Anti-spoofing check** (`require_authentication: true`, the default): the receiving server's verdict header must show DMARC pass (or SPF and DKIM pass), so spam that merely *pretends* to be you is rejected.
Rejected messages are never stored; their sender/subject/reason are listed in `data/mail_poll.json` and Brain Health shows an "N message(s) were NOT saved" note.
Even a message that got through would only become a stored source: nothing consequential is written without your approval.

Yahoo example:
```yaml
connectors:
  email:
    - name: yahoo-brain
      provider: yahoo
      user: your-new-address@yahoo.com
      capture_mailbox: SecondBrain
      allowed_senders: [yourname@gmail.com, you@icloud.com]   # the addresses YOU forward from
```
