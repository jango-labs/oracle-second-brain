# Architecture (as implemented)

```
 iPhone/iPad Shortcut --\                       Claude Desktop
 Browser/PWA (Jango AI) -+-> Tailscale Serve         | stdio
                          \     (HTTPS :10000)       v
                           v                  MCP adapter (apps/mcp, read-only token)
                 Jango AI (Next.js, 127.0.0.1:8720)  |
                 BFF proxy: holds admin token,       |
                 PIN-gated Protected unlock          |
                           |  HTTP + bearer token    |  HTTP + bearer token (read scope)
                           v                         v
                 +------------------- Brain API (FastAPI, 127.0.0.1:8710) -------------------+
                 |  routes -> BrainService (the ONE implementation of ask/search/entities/    |
                 |            projects/timeline/health) -> Retriever -> IndexStore            |
                 |  review decisions -> processor.apply -> vault Transactions                 |
                 +-----------------------------------+----------------------------------------+
                                                     | enqueue jobs
                                                     v
                 Brain worker (one job at a time): ingest pipeline, knowledge processor, indexing, web/video capture, snapshots
                                                     |
          +------------------------------------------+---------------------------------------------+
          v                      v                       v                      v                   v
   Source repository      Personal-Brain vault     SQLite (brain.db,       Search index          Ollama (127.0.0.1)
   brain/sources          Markdown/YAML + git      conversations.db)       FTS5 + LanceDB        gemma4:e4b, nomic
   immutable originals    (durable knowledge)      jobs, review, runs      + graph (rebuildable) (local only)
          \                      |                        /
           \---- Protected store (AES-256-GCM, brain/protected, key in Keychain; separate retrieval, never in the index)
```

## Layers and what is authoritative
| Layer | Location | Authoritative? |
|---|---|---|
| Original sources (immutable, SHA-256, read-only 0444) + `records/<id>.json` metadata | `brain/sources/` | **yes** |
| Knowledge (Markdown + YAML frontmatter, git history) | `brain/vault/Personal-Brain/` | **yes** |
| Protected (ciphertext) | `brain/protected/` | **yes** (key in Keychain) |
| Operational state: jobs, review queue, runs, conversations | `brain/data/sqlite/*.db` | yes (snapshotted) |
| Normalized text, FTS5, LanceDB vectors, graph | `brain/data/normalized`, `brain/data/index` | **no - rebuildable** |

## Request flows
* **Capture**: API/Shortcut/UI/CLI/inbox -> `SourceRepository.capture_file` (hash, duplicate check, verified immutable copy, record JSON) -> job `ingest.source`.
* **Ingestion stages (each recorded in `source_stages`)**: identify -> extract (PDF/DOCX/PPTX/XLSX/MD/TXT/HTML/EML/images with locators; OCR only for
  scanned pages) -> normalize -> sensitivity (sensitive docs are *not* analysed or indexed; user is asked) -> classify -> entities -> facts ->
  resolve (entity resolution, consolidation, conflict detection, confidence gate) -> write (one rollback-safe vault transaction + review items) -> index.
* **Failure handling**: transient errors retry with backoff (3 attempts); permanent ones (corrupt/unsupported) fail immediately; every final failure
  creates a visible review item and keeps the original. A crashed worker's jobs are re-queued.
* **Ask**: retrieve evidence (keyword + semantic + graph + temporal + source signals, reranked) -> if none: "I couldn't find that..." (the model is not called)
  -> else concise answer with `[E#]` citations -> UI shows Sources / Evidence / Confidence.
* **Review decisions**: approve/reject -> `processor.apply` -> same transaction machinery -> git commit tagged with the run id.

## Key design rules (enforced by tests)
1. Jango AI and Claude Desktop use the same `BrainService`; the MCP adapter only does HTTP and never touches storage.
2. Nothing consequential is written without approval (preferences/decisions/projects/people, supersession of user-stated facts, conflicts, entity merges).
3. A mention or plan is not a fact (deterministic hedge check); a fact needs a cited segment; AI-derived != user-stated (confidence model).
4. Vault writes detect concurrent edits (Obsidian) and refuse rather than overwrite; failures roll back.
5. Protected data is never in the shared index, is answered by the local model only, and is unreachable with read/capture tokens.
6. Everything binds to loopback; the only network exposure is Tailscale Serve (tailnet only).

Code map: `config.py secrets.py logging_setup.py auth.py services.py` - `db/` - `sources.py` - `ingest/` (extractors, pipeline, inbox, ocr) -
`knowledge/` (models, schema, vault, temporal, validate) - `processor/` - `search/` - `ai/` - `brain/` (service, ask, health, conversations) -
`api/` - `connectors/` - `web/` - `protected/` - `agents/` - `backup/` - `cli.py`.
