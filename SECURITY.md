# Security Policy

## Reporting a vulnerability

Please report privately through GitHub's **Report a vulnerability** (Security Advisories) on this repository rather than opening a public issue. Include steps to reproduce. This is an independent, volunteer-maintained project: we aim to acknowledge reports within 7 days, and there is no bounty.

## Design safeguards (as implemented)

- **Loopback only.** The Brain API, worker and web app bind to `127.0.0.1`; configuration refuses public hosts. Remote use is expected only through a private overlay network in front of loopback.
- **Scoped bearer tokens** (admin, capture, read). The MCP adapter for Claude Desktop gets a read-only token and cannot write.
- **Approval before consequential writes**: preferences, decisions, people, entity merges and conflicts go to a review queue.
- **Sensitive content** detected at ingest is not analysed or indexed until the owner decides. The Protected store is AES-256-GCM encrypted with the key in the macOS Keychain, answered only by the local model, and unreachable with read/capture tokens.
- **Local AI only** (Ollama on loopback). No cloud model is called by the Brain.
- **Email/calendar connectors are read-only by construction** (tested), and the capture mailbox uses a sender allow-list.

## Limits of these safeguards

Automated tests, secret scanning and dependency audits reduce risk; they do not prove the software is free of vulnerabilities. This project has not had an independent security assessment. It is designed for a single owner on a trusted personal machine; do not expose it directly to the internet.

## Your responsibilities

Keep secrets out of the repository, rotate any credential you accidentally expose, keep dependencies updated, and respect the terms of every data source and AI provider you enable.
