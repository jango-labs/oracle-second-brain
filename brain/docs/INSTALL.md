# Install / rebuild from scratch (Mac mini, Apple Silicon, macOS 26)

Everything is user-space: no Homebrew, no admin password, no Docker.

1. **uv + Python**: `curl -LsSf https://astral.sh/uv/install.sh | UV_NO_MODIFY_PATH=1 sh` (installs `~/.local/bin/uv`); `uv python install 3.12`.
2. **Brain**: `cd ~/JangoAI/apps/brain && ~/.local/bin/uv sync` then `.venv/bin/jangobrain init` (creates the tree, `config/brain.yaml`, the database
   and the `Personal-Brain` vault with a minimal `.obsidian`).
3. **MCP adapter**: `cd ~/JangoAI/apps/mcp && ~/.local/bin/uv sync`.
4. **Jango AI**: `cd ~/JangoAI/apps/jango-ai && npm install && npm run build` (Node 24 from `/usr/local/bin`).
5. **Ollama** (user-space tarball): download `ollama-darwin.tgz` from github.com/ollama/ollama/releases, extract to `~/JangoAI/ollama/`.
   Then `OLLAMA_HOST=127.0.0.1:11434 ~/JangoAI/ollama/ollama pull gemma4:e4b nomic-embed-text` (after the service is up).
6. **OCR helper** (Apple Vision, fully on-device): `swiftc -O -sdk /Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk tools/ocr.swift -o ~/JangoAI/bin/jango-ocr`
   (use an SDK whose Swift version matches your compiler: `swiftc -O` fails with "SDK is not supported by the compiler" otherwise).
7. **Secrets**: `jangobrain token ensure` (creates admin/read/capture tokens + UI cookie secret in the Keychain); optional `jangobrain ui-pin set`.
8. **Services**: `jangobrain service install all`. Then expose the UI on your tailnet (optional):
   `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg --https=10000 http://127.0.0.1:8720`.
9. **Claude Desktop**: see MCP.md (adds `jango-brain` to `claude_desktop_config.json`; restart Claude Desktop).
10. **Verify**: `.venv/bin/python -m pytest -q` (264 tests + 4 opt-in), `.venv/bin/python -m pytest -m ollama` (live model checks), `npm test` in jango-ai,
    `jangobrain backup snapshot --verify --restore-test`.

Uninstall: `jangobrain service uninstall <each>`; `tailscale serve --https=10000 off`; delete `~/JangoAI` and the `jango-brain` entry in Claude's config;
remove Keychain items with service `com.jango.brain`.
