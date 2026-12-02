# Jango Personal Second Brain (apps/brain)

Private, local-first second brain for one person on one Mac mini. Durable knowledge is plain Markdown/YAML in an Obsidian vault; originals are kept immutable;
indexes are rebuildable; AI is local (Ollama). Claude Desktop reaches it through a read-only MCP adapter; **Jango AI** (PWA) is the daily interface.

Status: all planned phases built and tested (see BUILD_LOG.md and docs/AUTONOMOUS_BUILD_REPORT.md for what is complete, what needs your credentials, and what is deferred).

Start here:
* Use it: open `https://your-mac.your-tailnet.ts.net:10000` (tailnet) or http://127.0.0.1:8720. Day-to-day commands: `docs/OPERATIONS.md`.
* Daily health: Jango AI -> Health. Backups: `docs/BACKUP.md`, `docs/RECOVERY.md`.
* Phone capture: `docs/MOBILE_CAPTURE.md`. Claude Desktop: `docs/MCP.md`.

Docs (`docs/`): ARCHITECTURE - INSTALL - CONFIGURATION - DATA_MODEL - SECURITY - MCP - BACKUP - RECOVERY - TROUBLESHOOTING - OPERATIONS - SERVICES - BENCHMARKS -
MOBILE_CAPTURE - CONNECTORS - PHOTOVAULT - AGENTS - PROTECTED - AUTONOMOUS_BUILD_REPORT; build journal: `BUILD_LOG.md`.

Repos: `apps/brain` (this), `apps/jango-ai` (Next.js PWA), `apps/mcp` (MCP adapter), `brain/vault/Personal-Brain` (knowledge, its own git history).
Tests: `.venv/bin/python -m pytest -q` (+ `-m ollama` for live-model checks, `-m keychain`), `npm test` in `apps/jango-ai`.
