import json
import logging

from jangobrain.config import LoggingSettings
from jangobrain.logging_setup import configure_logging


def _lines(path):
    return [json.loads(x) for x in path.read_text().splitlines()]


def test_json_fields_and_redaction(tmp_path):
    configure_logging("t", tmp_path, LoggingSettings(), console=False)
    logging.getLogger("x").info("hello", extra={"job_id": 5, "api_token": "abc", "nested": {"Password": "p"}})
    rec = _lines(tmp_path / "t.log")[-1]
    assert rec["event"] == "hello" and rec["job_id"] == 5 and rec["service"] == "t"
    assert rec["api_token"] == "[REDACTED]" and rec["nested"]["Password"] == "[REDACTED]"
    assert "abc" not in (tmp_path / "t.log").read_text()


def test_exception_logged(tmp_path):
    configure_logging("t", tmp_path, LoggingSettings(), console=False)
    try:
        1 / 0
    except ZeroDivisionError:
        logging.getLogger("x").error("boom", exc_info=True)
    rec = _lines(tmp_path / "t.log")[-1]
    assert rec["exc_type"] == "ZeroDivisionError"


def test_rotation_is_bounded(tmp_path):
    configure_logging("t", tmp_path, LoggingSettings(max_bytes=10_000, backup_count=2), console=False)
    lg = logging.getLogger("x")
    for i in range(500):
        lg.info("line %d %s", i, "x" * 100)
    files = sorted(p.name for p in tmp_path.glob("t.log*"))
    assert files == ["t.log", "t.log.1", "t.log.2"]
