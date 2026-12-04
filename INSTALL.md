# Installing The Oracle

**Verified:** macOS 26 on Apple silicon. **Unverified:** other macOS versions, Linux, Windows.

The Brain keeps all of its data under a root folder: `~/JangoAI` by default, or the folder in the `JANGO_ROOT` environment variable. Code and data are separate; this repository contains code only.

## 1. Try it (tests, synthetic data)

```bash
cd brain
uv sync --python 3.12
.venv/bin/python -m pytest -q -m "not ollama and not keychain"    # 313 tests, temporary folders only
cd ../jango-ai && npm ci && npm test && npm run build
```

## 2. Install for real use

1. Python 3.12 via [uv](https://docs.astral.sh/uv/), Node.js 24+, and [Ollama](https://ollama.com) listening on `127.0.0.1:11434`.
2. `export JANGO_ROOT=~/OracleData` (optional; default `~/JangoAI`).
3. `cd brain && uv sync && .venv/bin/jangobrain init` — creates the folder tree, `config/brain.yaml`, the database and an empty Obsidian vault.
4. `ollama pull gemma4:e4b && ollama pull nomic-embed-text`.
5. OCR helper (optional, for scanned PDFs): `swiftc -O tools/ocr.swift -o "$JANGO_ROOT/bin/jango-ocr"` (Xcode command-line tools).
6. `.venv/bin/jangobrain token ensure` — creates admin, read and capture tokens in the macOS Keychain.
7. `cd ../mcp && uv sync` (only if you want Claude Desktop access; see [brain/docs/MCP.md](brain/docs/MCP.md)).
8. `cd ../jango-ai && npm ci && npm run build`.
9. Start services: `brain/.venv/bin/jangobrain service install all` (launchd), or run the API, worker and web app manually as described in [brain/docs/OPERATIONS.md](brain/docs/OPERATIONS.md). The web app is at <http://127.0.0.1:8720>.
10. Phone capture (optional): [brain/docs/MOBILE_CAPTURE.md](brain/docs/MOBILE_CAPTURE.md). Email and calendar connectors: [brain/docs/CONNECTORS.md](brain/docs/CONNECTORS.md).

Reference: the original step-by-step build notes are in [brain/docs/INSTALL.md](brain/docs/INSTALL.md).

## Backup, restore, upgrade, uninstall

- Backup and recovery: [brain/docs/BACKUP.md](brain/docs/BACKUP.md), [brain/docs/RECOVERY.md](brain/docs/RECOVERY.md). `jangobrain backup snapshot --verify --restore-test` proves a snapshot can rebuild a working Brain.
- Upgrade: take a snapshot, `git pull`, `uv sync`, `npm ci && npm run build`, run the tests, restart the services.
- Uninstall: `jangobrain service uninstall <each>`, remove the `jango-brain` entry from Claude Desktop's config, delete Keychain items with service `com.jango.brain`, then delete the root folder only if you no longer need your knowledge.

## Validated installation

- **Platforms:** macOS 26 on Apple silicon (operational platform). Linux: Brain and web test suites pass in CI; OCR helper, Keychain and launchd integration are macOS-only. Windows: not supported.
- **Last validated:** 2026-12-04, fresh clone on macOS: Brain 313/313 tests (live-model and Keychain tests excluded), web type-check, 6/6 tests, build. Linux CI on every pull request.
