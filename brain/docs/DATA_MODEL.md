# Data model

## Durable knowledge: Markdown + YAML in `brain/vault/Personal-Brain` (Obsidian-compatible; open it with *Open folder as vault*)
Folders exactly as specified: `00_Inbox`, `01_People` ... `13_Reference`, `30_Journal`, `31_Timeline`, `40_Decisions`, `41_Preferences`, `42_Ideas`, `50_AI_Agents`,
`_System/{Templates,Taxonomy,Processing,Logs,Schemas}`. `Vault.init` refuses any non-empty directory, so no existing vault (e.g. `Jango Home`, untouched) can be initialised by accident.
A minimal `.obsidian/app.json` (new notes go to `00_Inbox`) is the only Obsidian config; no plugins.

A note = authoritative YAML frontmatter + your own Markdown + a rebuilt generated block:
```
---
id, type, title, aliases, status, created, updated, schema_version, tags, summary
<type-specific fields from _System/Schemas/<type>.yaml>
facts: [ {id, statement, confidence, origin, state, effective_from/to, evidence[], supersedes[], superseded_by, run_id, note} ]
relationships: [ {type, target, state, confidence, evidence[]} ]
---
# Title  + your text (preserved on every rewrite)
<!-- brain:generated:start --> Current knowledge / History / Relationships with [[wikilinks]] <!-- brain:generated:end -->
```
* **Object types are data**: 24 YAML schemas (person, place, trip, project, event, decision, preference, idea, product, purchase, restaurant, recipe, photography_location,
  photography_technique, equipment, article, book, video, document, home_asset, journal_entry, source, topic, agent). Add a type = add a YAML file (or run
  `jangobrain knowledge upgrade-schemas` to receive new built-ins without overwriting your edits). Templates are generated per type.
* **Provenance** (`Evidence`): source_id, source_type, source_title, location (URL/path), captured_at, locator (page / slide / sheet!range / section path / video timestamp / email part),
  extracted_at, confidence (0-1), processing_version (`proc-1/<model>`), excerpt, run_id. A non-user-stated fact must carry evidence (enforced).
* **Confidence**: CONFIRMED, EXPLICIT (you said it), OBSERVED (a source states it), INFERRED (AI-derived), UNCERTAIN, CONFLICTING, SUPERSEDED. **Temporal state**: CURRENT, PREVIOUS, SUPERSEDED with
  effective dates; facts are superseded or ended, never overwritten (`facts_as_of(date)` answers "what was true then").
* **Change tracking**: every write is a Transaction with a run id; `_System/Processing/runs/<run>.json` lists per-note action + before/after SHA-256; one git commit per run.
* Source notes (`13_Reference/Sources/`) are lightweight pointers created only when knowledge cites a source; the original stays in the repository.

## Source repository: `brain/sources/` (immutable)
`<documents|web|images|video|email|other>/<sha[:2]>/<sha256>/<filename>` (0444), `records/<source_id>.json` (authoritative metadata: type, original location/URL, capture time, hash,
processing state, **user_context kept separate from content**), `inbox/` (drop folder). `source_id = src-<first 12 hex of SHA-256>`. Duplicate content never creates a second source or new
knowledge: it adds a `capture_events` row and keeps any new "why" note. RAW photos / Lightroom catalogs are refused.
Supported extraction (`ingest/extractors`): PDF (per page; OCR only for scanned pages), DOCX (heading path, tables), PPTX (slide, notes), XLSX (sheet!range blocks), Markdown (heading path),
TXT/CSV/JSON, HTML (clean article), EML (headers, body, attachment list), images/screenshots/HEIC (EXIF + on-device Vision OCR), audio (stored, not transcribed).

## Operational state (SQLite `brain/data/sqlite/`)
`brain.db`: `jobs` (queue), `service_heartbeats`, `sources`, `capture_events`, `source_stages` (per-stage status/error), `review_items` (the Needs-review queue), `review_suppressions`
(rejected proposals are not re-proposed), `processing_runs`, `schema_migrations` (forward-only, v4). `conversations.db`: `conversations`, `messages` (Temporary Chat never writes here).
Conversation history is **not** knowledge until promoted: promotion captures only *your* messages as a user-authored source (`conversation:<id>`) that goes through the normal gate/review.

## Rebuildable derived data
`brain/data/normalized/<id>.json` (normalized documents with locators), `brain/data/index/index.db` (chunks, FTS5, graph nodes/edges, metadata incl. embedding model+digest) and
`index/lancedb` (768-d nomic vectors). Rebuild: `jangobrain index rebuild`. A changed embedding model/digest invalidates vectors automatically.

## Retrieval signals
FTS5/BM25 keyword + LanceDB cosine (with a calibrated relevance floor) fused by reciprocal rank; metadata filters (scope, type, kind); graph (entity linking by title/alias and 1-hop neighbours);
temporal (CURRENT preferred, SUPERSEDED/PREVIOUS demoted unless the wording asks for history or `as_of` is given); source/confidence/kind weights; rerank by term coverage and phrase match;
at most 3 chunks per object. Evidence packages carry id, text, state, confidence, effective dates, sources (title, locator, URL, `view_original`).
