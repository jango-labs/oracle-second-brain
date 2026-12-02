import pytest

from jangobrain.config import Settings, load_settings
from jangobrain.db.connection import connect
from jangobrain.db.migrations import migrate


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = load_settings(root=tmp_path / "JangoAI", env={})
    s.ai.max_semantic_distance, s.ai.semantic_band = 0.9, 0.9      # the fake hashed-BoW embedder lives on a different distance scale than nomic
    s.processing.enabled = False       # AI processing is exercised explicitly (with a scripted provider) in its own tests
    s.ensure_runtime_dirs()
    return s


@pytest.fixture
def conn(settings):
    c = connect(settings.db_path)
    migrate(c)
    yield c
    c.close()


REAL_OCR = __import__("pathlib").Path.home() / "JangoAI" / "bin" / "jango-ocr"


@pytest.fixture(autouse=True)
def _ocr_helper(monkeypatch):
    if REAL_OCR.exists():
        monkeypatch.setenv("JANGO_OCR_BIN", str(REAL_OCR))
