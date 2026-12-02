# Contributing to The Oracle — AI Second Brain

Thank you for your interest. The Oracle — AI Second Brain is an independent Jango Labs project maintained by one person, so response times vary.

1. Open an issue before a large change, so we can agree on the approach first.
2. Run the checks before opening a pull request: `cd brain && uv sync && .venv/bin/python -m pytest -q -m 'not ollama and not keychain'` and `cd jango-ai && npm ci && npm run typecheck && npm test && npm run build`. All must pass.
3. Tests must use the **synthetic** vault (`jangobrain.knowledge.synthetic`) or invented fixtures. Never commit a real vault, source document, email, calendar feed or database.
4. A mention is not a fact: keep the evidence, confidence and approval rules covered by tests.
5. Protected (encrypted) data must never enter the shared search index or a cloud model.
6. Never commit secrets, `.env` files, personal data or database files. If you expose a key by accident, revoke it first; deleting the file is not enough.

By contributing you agree that your contribution is licensed under the repository's license (see [LICENSE](LICENSE)).
