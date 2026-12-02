"""Opt-in checks against the REAL local models: `pytest -m ollama`. Guards the calibrated retrieval thresholds and JSON reliability."""
import pytest

from jangobrain.ai import tasks as T
from jangobrain.ai.ollama import OllamaProvider
from jangobrain.config import AISettings
from jangobrain.ingest.models import Segment
from jangobrain.knowledge.synthetic import seed
from jangobrain.knowledge.vault import Vault
from jangobrain.search.indexer import Indexer
from jangobrain.search.retrieve import Query, Retriever
from jangobrain.search.store import IndexStore

pytestmark = pytest.mark.ollama


@pytest.fixture(scope="module")
def real():
    p = OllamaProvider(AISettings())
    if not p.available():
        pytest.skip("local Ollama / configured chat model not available")
    return p


def test_embeddings_are_768d_and_semantically_ordered(real):
    a, b, c = real.embed(["How do I keep a camera locked on a flying bird?"], "query") + real.embed(["Use continuous autofocus with tracking for birds in flight."], "document") + real.embed(["Quarterly tax filing deadline"], "document")
    dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731
    assert len(a) == 768 and dot(a, b) > dot(a, c)


def test_calibrated_thresholds_separate_relevant_from_nonsense(real, settings, conn):
    vault = Vault.init(settings.vault_dir)
    seed(vault)
    store = IndexStore(settings)
    Indexer(settings, conn, store, real, vault).sync()
    r = Retriever(store, conn, real, AISettings().max_semantic_distance, AISettings().semantic_band)
    assert r.retrieve(Query("how do I keep my camera locked onto an unpredictable flying animal")).evidence       # conceptual, no shared keywords
    for nonsense in ("quarterly tax filing deadline for the Zanzibar subsidiary", "recipe for sourdough bread", "what is the capital of Mongolia"):
        assert r.retrieve(Query(nonsense)).evidence == [], nonsense


def test_structured_json_is_reliable(real):
    segs = [Segment(id="s0001", kind="paragraph", text="Use back-button focus to track birds. A shutter speed of 1/2000s freezes small wings.", locator="p. 1")]
    for fn in (lambda: T.classify(real, "Bird guide", segs), lambda: T.extract_entities(real, "Bird guide", segs), lambda: T.summarize(real, "Bird guide", segs)):
        obj, meta = fn()
        assert obj is not None and meta.valid_first_try
