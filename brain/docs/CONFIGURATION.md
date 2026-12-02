# Configuration

Precedence: built-in defaults < `~/JangoAI/config/brain.yaml` < environment (`JANGO_ROOT`, `JANGO_CONFIG`, `JANGO_API_HOST`, `JANGO_API_PORT`,
`JANGO_LOG_LEVEL`). Unknown keys are rejected at startup. **Secrets never go in this file** (Keychain only).

```yaml
api:        {host: 127.0.0.1, port: 8710, max_upload_mb: 500}   # host must be loopback
logging:    {level: INFO, max_bytes: 5000000, backup_count: 5}
worker:     {poll_interval_seconds: 1.0, heartbeat_interval_seconds: 5, heartbeat_stale_after_seconds: 30, stale_job_seconds: 900,
             max_attempts: 3, retry_backoff_seconds: 30, inbox_scan_interval_seconds: 60}
paths:      {sources_dir: null, models_dir: null}   # e.g. sources_dir: /Volumes/NAS/Sources  (optional, never moved automatically)
ai:         {provider: local, base_url: "http://127.0.0.1:11434", chat_model: gemma4:e4b, embed_model: nomic-embed-text, num_ctx: 8192,
             keep_alive: 2m, request_timeout_seconds: 300, temperature: 0, embed_batch_size: 16, allow_external: false,
             max_semantic_distance: 0.42, semantic_band: 0.18}
processing: {enabled: true, auto_threshold: 0.8, window_chars: 5500, max_windows: 10, min_facts_new_entity: 2, version: proc-1}
connectors:
  email:                      # read-only; password in Keychain: jangobrain secret set email_password_<name>
    - {name: gmail-main, provider: gmail, user: you@gmail.com}      # needs a Google app password (2-step verification on)
    - {name: yahoo-main, provider: yahoo, user: you@yahoo.com}      # needs a Yahoo app password
  calendars:                  # read-only ICS; feed URL in Keychain: jangobrain secret set calendar_url_<name>
    - {name: home, kind: ics_url}                                   # Google "secret address in iCal format" / iCloud public link
    - {name: local, kind: ics_file, path: /path/to/calendar.ics}
  photovault: {enabled: false, base_url: "http://127.0.0.1:8740"}   # see PHOTOVAULT.md
  live_search_timeout_seconds: 8
```
After editing: `jangobrain service restart brain-api && jangobrain service restart brain-worker`.

Policy knobs that matter: `processing.auto_threshold` (higher = more goes to review), `processing.min_facts_new_entity` (a new note needs this many confident facts),
`ai.max_semantic_distance` (lower = stricter "found" decisions). The autonomy rules (what is never automatic) are code, not config: `processor/gate.py`.

Layout under `~/JangoAI` (internal SSD `/System/Volumes/Data`; `~` = `~`):
`apps/{brain,jango-ai,mcp}`, `bin/jango-ocr`, `ollama/`, `models/ollama` (model store), `config/` (brain.yaml, agents/, shortcuts/ [token-bearing, excluded from snapshots]),
`brain/{vault/Personal-Brain, sources, protected, data/{sqlite,normalized,index}, snapshots, test-vault}`, `logs/`, `temp/`, `docs/benchmarks`.
`brain/test-vault` is the synthetic Phase 2 fixture; the real vault never contains synthetic data.

launchd environment (set in the plists): `JANGO_ROOT`, and for Ollama `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_MODELS`, `OLLAMA_KEEP_ALIVE=2m`,
`OLLAMA_MAX_LOADED_MODELS=2`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`.
