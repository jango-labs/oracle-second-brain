"""Structured JSON logging with rotation and field redaction."""
from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import LoggingSettings

SENSITIVE_KEYS = ("password", "secret", "token", "authorization", "api_key", "apikey", "cookie")
_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "fields"}


def redact(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if any(s in k.lower() for s in SENSITIVE_KEYS):
            out[k] = "[REDACTED]"
        elif isinstance(v, dict):
            out[k] = redact(v)
        else:
            out[k] = v
    return out


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "event": record.getMessage(),
        }
        extra = {k: v for k, v in record.__dict__.items() if k not in _RESERVED}
        if extra:
            entry.update(redact(extra))
        if record.exc_info:
            # exception type + traceback only; messages could embed content, so keep the type prominent
            entry["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            entry["traceback"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def configure_logging(service: str, logs_dir: Path, cfg: LoggingSettings, console: bool = True) -> logging.Logger:
    """Configure the root logger for a service process. Safe to call repeatedly."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
    root.setLevel(cfg.level)
    fmt = JsonFormatter(service)
    fh = RotatingFileHandler(
        logs_dir / f"{service}.log", maxBytes=cfg.max_bytes, backupCount=cfg.backup_count, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if console:
        ch = logging.StreamHandler(sys.stderr)
        ch.setFormatter(fmt)
        root.addHandler(ch)
    # route uvicorn through our handlers (it otherwise installs its own formatting)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    return logging.getLogger(service)
