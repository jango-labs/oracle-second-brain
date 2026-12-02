# Operations: day-to-day instructions

Run commands from `~/JangoAI/apps/brain` (the CLI is `.venv/bin/jangobrain`; shown below as `jangobrain`).
Tip: `alias jangobrain=~/JangoAI/apps/brain/.venv/bin/jangobrain`

## Start, stop, check services
```
jangobrain service status            # all five services (loaded / pid / port)
jangobrain service restart brain-api # restart one (names: ollama brain-api brain-worker jango-ai snapshot)
jangobrain service install all       # (re)install every launchd job from the current code/config
jangobrain service uninstall jango-ai
```
Reboot: nothing to do. All services start at login. (Always-on needs auto-login or a logged-in session; see TROUBLESHOOTING.)

## Check health
* Jango AI -> **Health** (or Today shows a banner when something is wrong).
* CLI: `jangobrain health` (API-less check) or `curl -s http://127.0.0.1:8710/health`.
* Full report: Jango AI `/health`, or MCP tool `get_brain_health`.

## Use the system
* Open `https://your-mac.your-tailnet.ts.net:10000` from a Tailscale device (or http://127.0.0.1:8720 on the Mac).
* Capture from the command line: `jangobrain sources capture ~/some.pdf --context "why I saved it"`; or drop files into
  `~/JangoAI/brain/sources/inbox/` (picked up within a minute, then removed from the inbox); or put `.md` notes in the vault's `00_Inbox`
  (copied, never moved or edited).

## View failed jobs and failed sources
```
sqlite3 ~/JangoAI/brain/data/sqlite/brain.db "select id,type,attempts,last_error from jobs where status='failed'"
jangobrain sources list | grep -E "failed|unsupported"
jangobrain sources retry <source_id>      # or: jangobrain sources retry-failed
```
Failures also appear in Jango AI -> Review (with Retry / Dismiss) and Brain Health. Nothing is ever dropped silently.

## Review pending knowledge
Jango AI -> **Review**. Each item shows the proposal and the evidence. Approvals are normal vault transactions (run id + git commit).
Undo a processing run (only if safe): `jangobrain knowledge revert-run --run <run_id> ~/JangoAI/brain/vault/Personal-Brain`.

## Rebuild indexes (all rebuildable from the vault + source repository)
```
jangobrain index status
jangobrain index sync                 # incremental
jangobrain index rebuild              # drop and rebuild everything (re-embeds; a few minutes per 1000 chunks)
jangobrain index rebuild --no-vectors # keyword + graph only (fast, no Ollama needed)
jangobrain sources rebuild-index      # rebuild the sources table from records/*.json
jangobrain sources verify             # every original still matches its SHA-256
```

## Back up and restore
```
jangobrain backup snapshot --verify --restore-test   # take, verify and restore-test a snapshot now
jangobrain backup list
jangobrain backup restore-test [id]                  # prove a snapshot restores into a scratch dir
jangobrain backup restore <id> --into ~/restore-trial   # rebuild a full tree somewhere NEW (never overwrites live data)
```
Details and the real-disaster procedure: BACKUP.md and RECOVERY.md.

## Change the local model
1. `~/JangoAI/ollama/ollama pull <model>` (use `OLLAMA_HOST=127.0.0.1:11434`).
2. Edit `~/JangoAI/config/brain.yaml`: `ai: {chat_model: <model>}`. (Embedding model change forces a vector rebuild automatically.)
3. `jangobrain service restart brain-api && jangobrain service restart brain-worker`.
4. Optional: `jangobrain ai bench --models <old>,<new>` and compare with BENCHMARKS.md.
A different provider is a code-level extension point (`ai/provider.py`); cloud providers are off (`ai.allow_external: false`).

## Troubleshoot Ollama
* `jangobrain ai status` / `jangobrain ai ping` (loads the model, embeds a string).
* `curl http://127.0.0.1:11434/api/version`; log: `~/JangoAI/logs/ollama.launchd.log`.
* Model memory: `OLLAMA_HOST=127.0.0.1:11434 ~/JangoAI/ollama/ollama ps` (models unload ~2 min after last use).
* Restart: `jangobrain service restart ollama`. If Ollama is down the Brain keeps working: keyword search, capture and review continue;
  AI processing retries with backoff; Ask shows the retrieved evidence with a clear message.

## Troubleshoot Tailscale
* `/Applications/Tailscale.app/Contents/MacOS/Tailscale status` and `... serve status` (expect :443 -> 3000, :8443 -> 8765, :10000 -> 8720).
* Re-add Jango AI: `.../Tailscale serve --bg --https=10000 http://127.0.0.1:8720`. Remove: `.../Tailscale serve --https=10000 off`.
* Phone cannot reach it: open the Tailscale app, confirm it is Connected and MagicDNS is on.

## Logs
`~/JangoAI/logs/`: `brain-api.log`, `brain-worker.log` (JSON lines, rotated 5 MB x 5), `*.launchd.log` (stdout/stderr of each service),
`model-pull.log`. Ingestion failures: grep the worker log for `"event": "job failed"` or `ingest stage failed`. Logs contain ids, stages and
error types, not document text.

## Credentials (Keychain, service `com.jango.brain`)
`api_token_admin|read|capture`, `protected_key`, `ui_pin`, `ui_cookie_secret`, `email_password_<account>`, `calendar_url_<name>`.
`jangobrain token ensure|show <scope>|rotate <scope>`, `jangobrain ui-pin set`, `jangobrain secret set <name>`.
