"""On-device OCR through the compiled Apple Vision helper (tools/ocr.swift). Used only as a fallback."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from ..config import Settings


class OcrUnavailable(RuntimeError):
    pass


def ocr_binary(settings: Settings) -> Path:
    return Path(os.environ["JANGO_OCR_BIN"]) if os.environ.get("JANGO_OCR_BIN") else settings.root / "bin" / "jango-ocr"


def run_ocr(settings: Settings, path: Path, pages: list[int] | None = None, timeout: int = 300) -> list[tuple[int, str]]:
    exe = ocr_binary(settings)
    if not exe.exists():
        raise OcrUnavailable(f"OCR helper not built: {exe} (run: make -C apps/brain ocr, see INSTALL.md)")
    cmd = [str(exe), str(path)] + ([",".join(map(str, pages))] if pages else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise OcrUnavailable(f"OCR failed ({r.returncode}): {r.stderr.strip()[:200]}")
    return [(p["page"], p["text"]) for p in json.loads(r.stdout)["pages"]]
