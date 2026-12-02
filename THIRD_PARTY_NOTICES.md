# Third-party notices

Direct dependencies of this repository and their licences, generated from the installed packages. Transitive dependencies carry their own licence files in `node_modules/` and the Python virtual environment.


## Brain service (`brain/`)

| Package | Version | Licence | Source |
|---|---|---|---|
| fastapi | 0.142.2 | MIT | PyPI |
| uvicorn | 0.54.0 | BSD-3-Clause | PyPI |
| pydantic | 2.13.5 | MIT | PyPI |
| PyYAML | 6.0.3 | MIT | PyPI |
| pypdf | 6.19.0 | BSD-3-Clause | PyPI |
| python-docx | 1.2.0 | MIT | PyPI |
| python-pptx | 1.0.2 | MIT | PyPI |
| openpyxl | 3.1.5 | MIT | PyPI |
| beautifulsoup4 | 4.15.0 | MIT License | PyPI |
| lxml | 6.1.3 | BSD-3-Clause | PyPI |
| pillow | 12.3.0 | MIT-CMU | PyPI |
| python-multipart | 0.0.32 | Apache-2.0 | PyPI |
| trafilatura | 2.3.0 | Apache-2.0 | PyPI |
| httpx | 0.28.1 | BSD-3-Clause | PyPI |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | PyPI |
| lancedb | 0.39.0 | Apache Software License | PyPI |
| pyarrow | 25.0.1 | Apache-2.0 | PyPI |
| numpy | 2.5.3 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | PyPI |
| mcp | 2.3.0 | MIT | PyPI |
| yt-dlp | 2026.8.19 | Unlicense | PyPI |
| icalendar | 7.3.0 | BSD-2-Clause | PyPI |
| pillow_heif | 1.8.0 | BSD-3-Clause | PyPI |
| recurring-ical-events | 3.8.2 | LGPL-3.0-or-later | PyPI |
| pytest | 9.1.1 | MIT | PyPI |
| httpx | 0.28.1 | BSD-3-Clause | PyPI |
| jango-mcp | 0.1.0 | MIT (this repository, `mcp/`) | local |

## MCP adapter (`mcp/`)

| Package | Version | Licence | Source |
|---|---|---|---|
| mcp | 2.3.0 | MIT | PyPI |
| httpx | 0.28.1 | BSD-3-Clause | PyPI |

## Web app (`jango-ai/`)

| Package | Version | Licence | Source |
|---|---|---|---|
| @fontsource-variable/inter | 5.3.0 | OFL-1.1 | npm |
| @fontsource-variable/inter-tight | 5.3.0 | OFL-1.1 | npm |
| @fontsource/ibm-plex-mono | 5.3.0 | OFL-1.1 | npm |
| next | 16.5.0 | MIT | npm |
| react | 19.3.0 | MIT | npm |
| react-dom | 19.3.0 | MIT | npm |
| @types/node | 24.19.1 | MIT | npm (dev) |
| @types/react | 19.3.0 | MIT | npm (dev) |
| @types/react-dom | 19.3.0 | MIT | npm (dev) |
| typescript | 5.9.3 | Apache-2.0 | npm (dev) |


## Licence notes

- `recurring-ical-events` is LGPL-3.0-or-later and is used as an unmodified, separately installed library.
- `pillow-heif` wheels bundle `libheif` (LGPL); it is installed from PyPI, not redistributed here.

## Models and services (not bundled)

- Local models are pulled by the user through Ollama (for example `gemma4:e4b` for generation and `nomic-embed-text` for embeddings); each model carries its own licence.
- `yt-dlp` (Unlicense) is used only when the owner captures a video link.

