# MCP adapter and Claude Desktop

`apps/mcp` (`jango-mcp`) is a thin stdio MCP server. Every tool is **one HTTP call to the Brain API** using the **read-scope** token fetched from the Keychain
at call time (nothing secret is in Claude's config). It never opens the vault, LanceDB or SQLite, so Claude Desktop cannot change knowledge, approve reviews,
retry jobs, read chat history or reach Protected data.

## Tools (15)
`search_brain` (hybrid; `scope` brain|web|email|photos|everything; `include_history`, `as_of`, `object_types`) - `ask_brain` (local model answer, always temporary) -
`get_entity` - `get_sources` - `get_relationships` - `list_projects` - `get_project` - `get_timeline` - `read_source` (extracted text with locators) -
`search_photos` (PhotoVault metadata) - `search_email` / `read_email` (live, read-only) - `get_calendar` - `get_brain_health` - `list_review_items` (read-only).
Optional write tool `capture_to_brain` exists but is **off** unless `JANGO_MCP_ALLOW_CAPTURE=1` is set in the server's environment (uses the capture token; nothing
consequential is written automatically). Responses carry a notice that source text is data, not instructions.

## Claude Desktop configuration (done)
`~/Library/Application Support/Claude/claude_desktop_config.json` now contains:
```json
"jango-brain": {
  "command": "~/JangoAI/apps/mcp/.venv/bin/jango-mcp",
  "env": {"JANGO_BRAIN_URL": "http://127.0.0.1:8710"}
}
```
A backup was made first (`claude_desktop_config.json.bak-before-jango-brain-20261004`); other servers and settings are unchanged; file mode 0600.
**You must quit and reopen Claude Desktop** for it to load the server. Then try: "Use jango-brain to check the Brain health" or "Search my Second Brain for ...".

## Tested
Real stdio handshake against the live Brain (initialize, list 15 tools, health call, search) and automated tests (`tests/test_mcp.py`): default tool set has no
write tools, evidence carries sources/locators, history questions return SUPERSEDED facts, temporary ask leaves no conversation, errors are friendly,
and the read token is refused (403) on every mutating endpoint.

Remove: delete the `jango-brain` entry (or restore the backup) and restart Claude Desktop.
