# Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Jango AI says "The Brain service is not reachable" | brain-api not running | `jangobrain service status`; `jangobrain service restart brain-api`; log `logs/brain-api.launchd.log` |
| Health: "background worker is not_running/stale" | worker stopped | `jangobrain service restart brain-worker` (jobs left running are re-queued automatically) |
| Health: "local model service is not reachable" | Ollama down | `jangobrain service restart ollama`; see OPERATIONS.md. Keyword search still works |
| Health: "model_missing" | configured model not pulled | `ollama pull <model>` or fix `ai.chat_model` |
| Ask answers "I couldn't find that..." for something you saved | not yet processed, or processed but no knowledge extracted | Sources page: state must be `processed`; try keywords from the document; check Review for held items; `jangobrain index sync` |
| Source stuck in `failed` | extractor error / corrupt file / Ollama outage | Review -> Retry, or `jangobrain sources retry <id>`; reason is in `last_error` and the stage table |
| Source `unsupported` | no extractor for that file type | stays preserved; see supported types in DATA_MODEL.md |
| Scanned PDF/image has no text | OCR helper missing | `swiftc -O -sdk <matching SDK> tools/ocr.swift -o ~/JangoAI/bin/jango-ocr` (INSTALL.md) |
| Web capture failed | login/JavaScript-only page, or private address blocked | Review shows the reason; save the text/PDF instead |
| Video has no transcript | the video has no captions | metadata is saved; nothing is invented |
| `launchctl bootstrap ... Input/output error` | service still unloading | re-run `jangobrain service install <name>` (it now waits and retries) |
| Services not running after reboot | nobody logged in | LaunchAgents start at login: enable automatic login for this Mac mini account, or log in once |
| Phone cannot open the app | Tailscale off / Serve entry missing | OPERATIONS.md -> Tailscale |
| PWA does not offer "install" | page not on HTTPS | use the `https://...:10000` Tailscale URL (service workers need a secure context) |
| Protected panel says "locked" | no PIN set | `jangobrain ui-pin set`, then `jangobrain service restart jango-ai` |
| 401 from the API | missing/rotated token | `jangobrain token show admin`; rotation takes effect within 30 s |
| `uv: command not found` | uv is not on PATH | use `~/.local/bin/uv` |
| Disk low warning | models + snapshots | `~/JangoAI/ollama/ollama rm <unused model>`; prune old snapshots (`jangobrain backup prune`) |
| Index "stale"/"embeddings pending" | Ollama was down during processing | `jangobrain index sync` once Ollama is back |
| Obsidian shows a note changed by the Brain | expected: Brain edits go through transactions | Obsidian reloads; your own text outside the generated block is preserved |

Still stuck: `jangobrain health`, then read the last 50 lines of `logs/brain-worker.log`.
