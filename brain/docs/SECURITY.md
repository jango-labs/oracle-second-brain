# Security

## Perimeter
* Every service binds to **127.0.0.1**. The API refuses non-loopback hosts at config validation. The only network exposure is **Tailscale Serve**
  (tailnet-only HTTPS :10000 to Jango AI); no Funnel, no public Internet. Existing Tailscale proxies (:443, :8443) were not changed.
* Jango AI requires no login (per the specification), so **any device on your tailnet can use it**. Authentication is designed in (bearer tokens
  on the API; a PIN gate for Protected data in the UI) and becomes mandatory if you ever expose it publicly or add users.

## Tokens (Keychain `com.jango.brain`, compared in constant time, cached 30 s so rotation is quick)
| Scope | Held by | Can |
|---|---|---|
| `admin` | Jango AI server (never sent to the browser) | everything, including review decisions, retries, conversations, Protected |
| `read` | MCP adapter (Claude Desktop) | search/read evidence, entities, sources, timeline, health. **Cannot** write, decide reviews, retry jobs, read conversations or Protected data; `ask` is forced to temporary |
| `capture` | iPhone/iPad Shortcut | only `POST /v1/capture/*` (add items to the inbox pipeline) |
Rotate: `jangobrain token rotate <scope>` (then re-generate the Shortcut for `capture`). `/health` is open and reveals no content or paths.

## Browser-facing proxy (Jango AI)
Only allow-listed Brain paths are reachable; `/openapi.json`, `/docs` etc. are not proxied. Protected endpoints need a signed 15-minute unlock cookie
(HMAC, HttpOnly, SameSite=Strict) obtained with the PIN (rate-limited 5/min). **If no PIN is configured, Protected data is disabled in the app.**
The `/api/capture/*` route forwards only the caller's own capture token to the Brain; it never uses the admin token.

## Data protection
* Originals are immutable (0444), hash-verified, and never rewritten by processing. Vault writes use optimistic concurrency (a note edited in Obsidian
  after being loaded is never overwritten) and roll back on failure. Deletion is not available to automation.
* **Protected** (Health, Finance, Insurance, Tax, Legal, Identity): AES-256-GCM per file (AAD binds category/id), 0600 files in a 0700 directory, key only in the Keychain,
  identifiers minimized before storage/embedding (SSN, Luhn-valid cards, IBAN, labelled passport/account/policy numbers -> last-4), no plaintext index, local model only
  (external providers refused), never reachable by MCP or Shortcut tokens. Documents with such identifiers found during normal ingestion are **not analysed or indexed**
  and the user is asked to move them. **Back up the key** (BACKUP.md) - without it Protected data is unrecoverable.
* Logs are structured, rotated, redact secret-looking fields, and never contain document text.
* Prompt-injection: MCP responses are tagged as untrusted data; the Brain's own extraction prompts treat source text as data; model output is schema-validated and gated;
  nothing from a source can trigger an action (agents only *propose*; no executors exist).
* Web capture only fetches public addresses (blocks private/loopback/link-local, re-checked on every redirect), bounded size/time/redirects.
* Email and calendar connectors are **read-only by construction** (IMAP: read-only SELECT, BODY.PEEK, allow-list of commands; calendar: ICS read).
* No cloud AI is enabled; `ai.allow_external` is false and cloud providers are unimplemented extension points.

## Known limitations
* Keychain `set` passes the value to `/usr/bin/security` on the command line (brief exposure to same-user processes); credential prompts use hidden input.
* The generated Shortcut file embeds the capture token (0600; excluded from snapshots). Treat it like a password; rotate if it leaks.
* No Time Machine / off-site backup is configured yet (BACKUP.md). Same-disk snapshots do not protect against disk failure.
* Anyone with shell access as this user can read the Keychain items; this is a single-user machine design.
