# Services and ports

All services run as per-user **launchd LaunchAgents** (`~/Library/LaunchAgents/com.jango.*.plist`), start at login, restart on crash
(`KeepAlive`, `ThrottleInterval 30` - at most one restart per 30 s, so a broken dependency cannot cause a boot loop), and log to
`~/JangoAI/logs/<name>.launchd.log`. There are no wrapper scripts and no start-order dependencies between services; each retries on its own.
Everything lives on the **internal SSD** (`~/JangoAI`), so no service depends on an external volume being mounted.

| Service (label) | What | Port | Reachable from |
|---|---|---|---|
| `com.jango.ollama` | Local model runtime (gemma4:e4b, nomic-embed-text). `KEEP_ALIVE=2m`, max 2 loaded models, 1 request at a time | 11434 | 127.0.0.1 only |
| `com.jango.brain-api` | Brain API (FastAPI): ask, search, sources, review, health, capture, protected | 8710 | 127.0.0.1 only |
| `com.jango.brain-worker` | Background worker: ingestion, processing, indexing, snapshots. One job at a time | - | - |
| `com.jango.jango-ai` | Jango AI web app / PWA (Next.js). Holds the admin token server-side | 8720 | 127.0.0.1; **tailnet** via Tailscale Serve `https://your-mac.your-tailnet.ts.net:10000` |
| `com.jango.snapshot` | Daily snapshot at 03:30 (verify; restore test on Sundays) | - | - |
| (reserved) PhotoVault local API | See PHOTOVAULT.md | 8740 | 127.0.0.1 |
| MCP adapter | Started by Claude Desktop over stdio (not a daemon) | - | - |

Existing, **untouched** services: Prompt Library (3000, Tailscale :443), Personal AI Hub (8765, Tailscale :8443).
Tailscale Serve HTTPS ports are limited to 443 / 8443 / 10000, hence Jango AI on 10000. Nothing is exposed with Funnel (no public Internet).

Manage: `jangobrain service install|uninstall|restart|status [name|all]`. Details: OPERATIONS.md.
