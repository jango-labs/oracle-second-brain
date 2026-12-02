"""Inbox scanning. The drop folder is ours (files are captured then removed); the vault's 00_Inbox is the user's (copy only)."""
from __future__ import annotations

import logging
import time

from ..config import Settings
from ..knowledge.markdown import parse
from ..sources import SourceRepository

log = logging.getLogger("jangobrain.inbox")
SETTLE_SECONDS = 3


def scan_drop_folder(settings: Settings, repo: SourceRepository) -> dict:
    repo.ensure_dirs()
    captured = dupes = skipped = 0
    for f in sorted((settings.sources_dir / "inbox").iterdir()):
        if not f.is_file() or f.name.startswith(".") or f.suffix in (".part", ".crdownload", ".tmp"):
            continue
        if time.time() - f.stat().st_mtime < SETTLE_SECONDS:  # still being written
            skipped += 1
            continue
        res = repo.capture_file(f, channel="inbox", original_location=f"inbox/{f.name}")
        f.unlink()  # safe: the verified copy is already in the repository
        captured += not res.duplicate
        dupes += res.duplicate
    return {"captured": captured, "duplicates": dupes, "skipped_in_progress": skipped}


def scan_vault_inbox(settings: Settings, repo: SourceRepository) -> dict:
    """Plain Markdown notes the user dropped into the vault's 00_Inbox become sources (copied, never moved or edited)."""
    d = settings.vault_dir / "00_Inbox"
    captured = 0
    if not d.is_dir():
        return {"captured": 0}
    for f in sorted(d.glob("*.md")):
        try:
            text = f.read_text(encoding="utf-8")
            if text.startswith("---"):
                try:
                    if "id" in parse(text)[0]:
                        continue  # a managed Brain note, not a user capture
                except ValueError:
                    pass
        except OSError:
            continue
        from ..sources import sha256_file

        if repo.by_hash(sha256_file(f)):
            continue  # already captured; avoid duplicate capture noise on every scan
        repo.capture_file(f, channel="vault-inbox", original_location=f"vault:00_Inbox/{f.name}")
        captured += 1
    return {"captured": captured}
