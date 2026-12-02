from __future__ import annotations

from pathlib import Path

from ..models import StoredOnly
from . import register


def extract_audio(path: Path, settings) -> None:
    raise StoredOnly("audio is stored with your item; automatic transcription is not installed")


register([".m4a", ".mp3", ".wav", ".webm", ".ogg", ".caf", ".aac", ".opus"], "audio", extract_audio)
