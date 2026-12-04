# Changelog

Versions follow [Semantic Versioning](https://semver.org).

## [1.0.0-rc.1] — Release candidate (community edition)

- Maturity reassessed: The Oracle is in daily operational use; the public community edition is a release candidate.
- CI: pull-request checks run on Linux; the macOS workflow runs on demand.
- Service status degrades gracefully where `launchctl` is unavailable; the APFS clone test runs on macOS only.
- Declared package versions aligned with the release version.
- Dependency updates grouped; repository rulesets protect `main` and release tags.
- Clean-install validation from a fresh clone on macOS (see README → Maturity).

## [0.9.0] — Beta (first public edition)

- First public release of the Brain service, the Oracle web app (`jango-ai/`) and the read-only MCP adapter.
- Fixed: snapshot verification ran `git bundle verify` in the caller's working directory and failed when that directory was not a git repository; it now verifies inside a temporary empty repository.
- Fixed: the synthetic test library contained a "future" trip dated November 2026, which made two tests fail once that date passed; it is now dated 2030.
- Web app: Next.js upgraded to 16.5.0 to address published advisories affecting 16.0.0–16.4.4.
- Public-edition hygiene: synthetic names in tests; personal-collection importers, the build journal and owner-specific guides removed; private hostnames, paths and contact details replaced with placeholders.
- Added CI (Brain tests on Linux for pull requests and on macOS in a separate workflow), secret scanning, CodeQL and Dependabot.
- Service status no longer fails when `launchctl` is unavailable (non-macOS); it reports the service as not loaded.
