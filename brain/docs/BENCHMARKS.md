# Local model benchmark (measured on this Mac mini: Apple M4, 16 GB)

Run: `jangobrain ai bench --models <a>,<b>,<c>` (data in `bench_data.py`, harness `ai/bench.py`, raw results `~/JangoAI/docs/benchmarks/*.json`).
Each model ran the same ~50 structured calls over 5 synthetic documents (field guide, hotel booking, meeting notes, a chat with a
"might go to Kyoto" mention, a recipe), plus 8 consolidation pairs and 6 RAG questions (2 unanswerable). Temperature 0, Ollama 0.35.1,
`num_ctx` 8192, Metal GPU, models loaded one at a time. Candidates were the current Ollama-library models in the 7-9B class.

| Model | Quality (weighted) | JSON valid 1st try | Entity F1 | Fact recall | Citation validity | Relationship recall | Consolidation (8) | RAG answerable / refusal | Mean latency / call | p95 | tok/s | Cold load | Process memory |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `qwen3.5:9b` | **0.848** | 100% | 0.594 | 0.683 | 0.8 | 0.875 | 1.0 | 1.0 / 1.0 | 8.39 s | 18.08 s | 15.1 | 5.3 s | 6.5 GB |
| `gemma4:e4b` | **0.835** | 100% | 0.588 | 0.883 | 1.0 | 0.625 | 0.75 | 1.0 / 1.0 | 5.08 s | 12.12 s | 24.4 | 7.3 s | 6.7 GB |
| `ministral-3:latest` | **0.838** | 87% | 0.3 | 0.883 | 1.0 | 0.875 | 0.875 | 1.0 / 1.0 | 31.85 s | 172.94 s | 17.4 | 7.2 s | 6.5 GB |

Quality weights: JSON validity 15%, entities 15%, facts 20%, citations 5%, uncertainty 5%, relationships 10%, consolidation 15%, RAG 15%, classify 2.5%, summary 2.5%.

## Focused consolidation test (20 labelled pairs: duplicate / update / supersede / context-specific / conflict / unrelated)
| Model | Accuracy | Missed conflicts (called duplicate/update/unrelated) | Mean latency | Misclassifications |
|---|---|---|---|---|
| `qwen3.5:9b` | 0.7 | 0 | 5.1 s | [['unrelated', 'context_specific'], ['context_specific', 'conflict'], ['duplicate', 'update'], ['unrelated', 'context_specific'], ['supersede', 'update'], ['update', 'duplicate']] |
| `gemma4:e4b` | 0.75 | 0 | 2.8 s | [['conflict', 'supersede'], ['duplicate', 'update'], ['duplicate', 'update'], ['conflict', 'supersede'], ['duplicate', 'update']] |

## Decision: default `gemma4:e4b`
* **Quality is a statistical tie** between qwen3.5:9b and gemma4:e4b (0.848 vs 0.835 on ~50 calls). gemma4 is better at the two things the
  Brain depends on most - faithful facts (0.88 vs 0.68) and valid citations (1.00 vs 0.80) - and slightly better on the larger consolidation
  test (0.75 vs 0.70). qwen3.5 is better at relationship extraction (0.88 vs 0.63).
* gemma4's consolidation mistakes are **conservative** (conflict called supersede; duplicate called update): both still reach human review
  or add a near-duplicate; qwen3.5 also made a *missed supersession*. Neither missed a conflict outright.
* gemma4 is **~1.7x faster** (24 vs 15 tok/s; 5.1 s vs 8.4 s per call, 2.8 vs 5.1 s per consolidation), which matters for interactive Ask.
* **ministral-3 (8B) was rejected**: only 87% first-try JSON validity and p95 latency of 173 s (runaway generations) - unsafe for background
  processing. It was removed from disk.
* Memory is the same for all (~6.6-6.9 GB process memory while loaded). Ollama is configured to unload models after 2 minutes idle and to hold
  at most two models (chat + the 370 MB embedder) so that Ask does not reload the chat model on every question.
* qwen3.5:9b remains installed as a documented alternative (`ai.chat_model: qwen3.5:9b`). Re-run the benchmark before switching.

Caveats: small synthetic samples (differences under ~0.05 are noise); the `uncertainty` metric did not discriminate (neither model reliably
labelled a hedged mention as uncertain), which is why the Brain adds a **deterministic hedge-lexicon check** on the cited sentence
(`processor/gate.py: calibrate_basis`) instead of trusting the model for that safety-critical distinction.

## Embedding calibration (nomic-embed-text, cosine distance)
| Query type | Best-hit distance |
|---|---|
| relevant (7 queries, including a conceptual one with no shared words) | 0.171 - 0.372 |
| unrelated / nonsense (7 queries) | 0.452 - 0.528 |

Hence `ai.max_semantic_distance: 0.42` and `ai.semantic_band: 0.18` (also drop hits farther than best+0.18). Guarded by the opt-in live test
`pytest -m ollama`. Without this floor a vector search always returns *something*, which would defeat "I couldn't find that".

## Resource behaviour measured on the live system
Idle: ollama ~350 MB (no model loaded), brain-api ~45 MB, brain-worker ~42 MB, jango-ai ~25 MB. During use: one chat model + embedder ~7 GB
for about 2 minutes after the last request, then back to idle. Processing is one job at a time; `window_chars` (5500) and `max_windows` (10)
bound the work per document.
