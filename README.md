# The Oracle — AI Second Brain

**A private, local-first memory for your life: capture what you already receive, let a local AI file the facts, and ask questions that come back with their evidence.**

![operational: in daily use](https://img.shields.io/badge/operational-in%20daily%20use-2f6f9f) ![public release: 1.0.0-rc.1 community edition](https://img.shields.io/badge/public%20release-1.0.0--rc.1%20community%20edition-1f6feb) ![License: MIT](https://img.shields.io/badge/license-MIT-green) ![Tests: 313 passing](https://img.shields.io/badge/brain%20tests-313%20passing-brightgreen)

![The Oracle — Today page with synthetic data](docs/screenshots/second-brain-today-1440.png)

> Screenshots show the application with a **synthetic** library (invented projects, companies, records and trips). No personal vault, document, email or database is included in this repository.

---

## Maturity

| Aspect | Assessment |
|---|---|
| **Operational maturity** | **Operational, in daily use.** The Brain API, worker and web app run continuously on the author's Mac (uninterrupted since 2026-11-12 at assessment); the knowledge vault is updated daily and snapshots are scheduled. |
| **Public edition** | **Community Edition.** Full source with a synthetic test library. No personal vault, document, email or database. |
| **Public release** | **1.0.0-rc.1, release candidate.** |
| **Supported platforms** | macOS 26 on Apple silicon (operational platform). Linux: Brain and web test suites pass in CI; OCR helper, Keychain and launchd integration are macOS-only. Windows: not supported. |
| **Validation** | 2026-12-04, fresh clone on macOS: Brain 313/313 tests (live-model and Keychain tests excluded), web type-check, 6/6 tests, build. Linux CI on every pull request. |
| **Before a stable 1.0.0** | Install the services with Ollama on a clean macOS account (not possible on the author's machine without disturbing the running instance), and run the four opt-in live-model/Keychain tests as a release check. |

Operational maturity describes the author's own installation; public release maturity describes this repository.

## Executive overview

Personal knowledge is spread across emails, receipts, bookings, PDFs, photos and notes. Finding a warranty date, a past purchase or the details of a trip usually means searching several places and trusting your memory.

**The Oracle** is a single-owner "second brain" that runs on your own Mac. You capture things you already have — forward an email, share a page from your phone, drop in a document — and a **local** language model extracts people, places, dates, purchases, decisions and facts into a plain-Markdown knowledge vault you can open in Obsidian. When you ask a question, it retrieves evidence first and answers only from that evidence, with citations. When it is unsure (is this the same person? did this trip actually happen?), it asks you in a Review list instead of guessing.

## Why I built it

Search tools find documents; they don't remember facts, keep track of what changed, or tell you how sure they are. Cloud assistants can answer questions about your life only if you send them your life. I wanted a system that (1) keeps every original untouched, (2) turns it into durable, human-readable knowledge I own, (3) never treats a plan or a mention as a fact, and (4) runs its AI entirely on my own machine.

## The solution

- **Originals are immutable** (hashed, read-only) and every derived fact points back to the passage it came from.
- **Knowledge is plain Markdown + YAML** in a git-versioned Obsidian vault; indexes are rebuildable from it.
- **A confidence model** separates user-stated, observed and AI-derived facts; "booked" is not "went".
- **Hybrid retrieval** (keyword + semantic + graph + temporal signals) finds evidence before any model is called; if there is no evidence, the model is not called at all.
- **The owner decides**: preferences, decisions, people, merges and conflicts wait for approval in Review.

## Key capabilities (implemented)

- **Capture** from the web app, an iOS/iPadOS Share-Sheet Shortcut, a watched inbox folder, a forwarding mailbox (sender allow-list), the CLI, or web/video links.
- **Ingest** PDF, DOCX, PPTX, XLSX, Markdown, text, HTML, email (EML) and images, with on-device OCR (Apple Vision) only for scanned pages.
- **Understand**: classification, entity and fact extraction, entity resolution, conflict detection and a confidence gate, written in one rollback-safe vault transaction.
- **Ask** with streamed answers, `[E#]` citations, the evidence list and a confidence level; follow-up questions keep context.
- **Today, Projects, Timeline, Collection, Sources and Health** views; trips that were only planned are offered for confirmation after their dates pass.
- **Protected store** for sensitive documents: AES-256-GCM, key in the macOS Keychain, never in the shared index, answered only by the local model.
- **Read-only connectors** for email (IMAP) and calendars (ICS), and a read-only **MCP adapter** so Claude Desktop can query the Brain under a read-scoped token.
- **Snapshots, verification and restore tests**, plus an optional mirror to a separate disk or NAS that never deletes and is verified by re-hashing.

## See it in action

| Ask, with evidence | Review queue | Projects |
|---|---|---|
| ![Ask](docs/screenshots/second-brain-ask-1440.png) | ![Review](docs/screenshots/second-brain-review-1440.png) | ![Projects](docs/screenshots/projects-1440.png) |

| Timeline | Collection | Brain health |
|---|---|---|
| ![Timeline](docs/screenshots/timeline-1440.png) | ![Collection](docs/screenshots/collection-1440.png) | ![Health](docs/screenshots/health-1440.png) |

## Architecture

```mermaid
flowchart TB
    subgraph Clients
        PWA["Oracle web app / PWA<br/>(jango-ai, Next.js, 127.0.0.1)"]
        SC["iOS/iPadOS Share Shortcut"]
        CD["Claude Desktop"]
    end
    MCP["MCP adapter (mcp/)<br/>read-only token, HTTP only"]
    subgraph Brain["Brain service (brain/, FastAPI on 127.0.0.1)"]
        API["API routes"] --> SVC["BrainService<br/>ask · search · entities · projects · timeline · health"]
        SVC --> RET["Retriever<br/>FTS5 + LanceDB vectors + graph + temporal"]
        W["Worker (one job at a time)<br/>ingest → extract → sensitivity → classify →<br/>entities → facts → resolve → write → index"]
        REV["Review queue<br/>owner approves consequential writes"]
    end
    SRC[("Source repository<br/>immutable originals")]
    V[("Obsidian vault<br/>Markdown + YAML + git")]
    IDX[("Rebuildable indexes<br/>SQLite FTS5 · LanceDB")]
    P[("Protected store<br/>AES-256-GCM, key in Keychain")]
    OL["Ollama on loopback<br/>chat + embeddings"]

    PWA -->|bearer token| API
    SC -->|capture token| API
    CD -->|stdio| MCP -->|read token| API
    API --> W
    W --> SRC & V & IDX
    W --> REV --> V
    RET --> IDX
    SVC <--> OL
    W <--> OL
    P -. never indexed .- IDX
```

Details: [brain/docs/ARCHITECTURE.md](brain/docs/ARCHITECTURE.md) · [DATA_MODEL](brain/docs/DATA_MODEL.md) · [SECURITY](brain/docs/SECURITY.md) · [BENCHMARKS](brain/docs/BENCHMARKS.md).

## AI implementation

| Concern | How it is handled |
|---|---|
| Where AI is used | Classification, entity/fact extraction, answering from retrieved evidence, embeddings for semantic search |
| Where deterministic code is used | Hashing and storage of originals, sensitivity gate, hedge detection ("a mention or plan is not a fact"), entity-resolution rules, confidence model, vault transactions, retrieval ranking, snapshots |
| Models | Local only, through Ollama: `gemma4:e4b` (chat, default) and `nomic-embed-text` (embeddings); configurable |
| Local vs cloud | Everything runs on the Mac. Claude Desktop can *read* through MCP if the owner connects it; the Brain itself calls no cloud model |
| Retrieval | Keyword (FTS5) + semantic (LanceDB) + graph + temporal + source signals, reranked; semantic distance thresholds calibrated on real queries (see BENCHMARKS) |
| Hallucination controls | No evidence → no model call ("I couldn't find that"); answers must cite `[E#]` evidence; AI-derived facts never outrank user-stated ones |
| Human oversight | Review queue for consequential writes; the owner's answers are remembered and settle future questions |
| Privacy | Sensitive documents are held back from analysis until the owner decides; Protected data is never indexed or sent to a cloud model |

## Practical value

**Intended benefits** (design goals): less time hunting through email and folders; reliable answers to "when / where / how much / did I" questions with the source attached; warranty and renewal awareness; and personal knowledge that stays readable and portable as plain files.

**Demonstrated here**: 313 automated tests cover ingestion, extraction rules, entity resolution, the confidence model, retrieval, the API, connectors' read-only guarantees, snapshots, restore and the MCP adapter. No usage or time-saving metrics are claimed.

## Technology stack

| Layer | Technology |
|---|---|
| Brain service | Python 3.12, FastAPI, Uvicorn, Pydantic, SQLite (FTS5), LanceDB, PyArrow, `cryptography`, `uv` |
| Document handling | pypdf, python-docx, python-pptx, openpyxl, BeautifulSoup/lxml, trafilatura, Pillow (+HEIF), Apple Vision OCR helper (Swift) |
| AI | Ollama (local chat + embeddings), MCP for Claude Desktop |
| Web app | Next.js 16, React 19, TypeScript; installable PWA (phone capture uses an Apple Shortcut) |
| Storage | Markdown/YAML vault (Obsidian-compatible) with git history |

## Security and responsible AI

See [SECURITY.md](SECURITY.md) and [brain/docs/SECURITY.md](brain/docs/SECURITY.md). Highlights: loopback-only services; scoped bearer tokens (admin, capture, read); a read-only MCP adapter; read-only email and calendar connectors (tested); sensitivity detection at ingest; an encrypted Protected store; verified snapshots. Automated tests are not a security guarantee, and the software has not been independently assessed.

## Installation and usage

**Verified:** macOS 26 on Apple silicon, Python 3.12 (via `uv`), Node.js 24, Ollama. Linux and Windows are **unverified** (OCR, Keychain and launchd integration are macOS-specific). Full guide: [INSTALL.md](INSTALL.md) · settings: [brain/docs/CONFIGURATION.md](brain/docs/CONFIGURATION.md).

```bash
git clone https://github.com/jango-labs/oracle-second-brain.git
cd oracle-second-brain/brain
uv sync
.venv/bin/python -m pytest -q -m "not ollama and not keychain"   # 313 tests, synthetic data
```

## Known limitations

- **Single owner, single Mac.** No multi-user support.
- A small local model occasionally misreads documents; that is why uncertain items go to Review.
- macOS-specific pieces: OCR helper (Apple Vision), Keychain secrets, launchd services, Shortcuts capture.
- Email connectors support Gmail and Yahoo over IMAP with app passwords; calendars via ICS feeds only.
- The web app is a personal interface, not hardened for exposure beyond loopback or a private network.
- Live-model and Keychain tests (4) are opt-in and were not part of the automated run.

## Roadmap

Ideas under consideration, **not implemented**: a guided first-run setup, packaged installers, more capture connectors, and local re-ranking models. Nothing on this list is promised.

## Development philosophy

I conceived The Oracle, defined what it must and must never do (immutability, evidence, approval, local-only AI), made the architecture decisions and validated it against my own real use. The code was produced through **AI-assisted development** (Anthropic's Claude Code) under my direction and review, then tested and refined over many iterations. I did not hand-write every line; equally, the AI did not decide what the product is or whether it works — those judgments are mine.

## Related projects

Part of [Jango Labs](https://github.com/jango-labs). The Oracle is the knowledge layer of the [AI Universe](https://github.com/jango-labs/ai-universe) ecosystem (its Knowledge agent reads the Brain through a read-only API) and links to [AI PhotoVault](https://github.com/jango-labs/ai-photovault) for photography records.

## License

[MIT](LICENSE). Third-party components: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
