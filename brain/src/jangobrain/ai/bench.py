"""Benchmark candidate local models on representative Personal-Brain tasks and report measured results."""
from __future__ import annotations

import json
import re
import statistics
import subprocess
import time
from pathlib import Path

from ..config import Settings
from . import bench_data as D
from . import tasks as T
from .base import ProviderUnavailable
from .ollama import OllamaProvider


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9/ ]", "", s.lower()).strip()


def _match(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    return bool(a and b and (a == b or a in b or b in a))


def _ollama_rss_mb() -> float:
    out = subprocess.run(["ps", "-axo", "rss=,command="], capture_output=True, text=True).stdout
    return round(sum(int(l.split(None, 1)[0]) for l in out.splitlines() if "ollama" in l.lower() and "bench" not in l.lower()) / 1024)


def _mem(provider: OllamaProvider) -> dict:
    loaded = provider.info().get("loaded", [])
    return {"model_mb": max((m["size_mb"] for m in loaded), default=0), "ollama_rss_mb": _ollama_rss_mb()}


def bench_model(settings: Settings, model: str, log=print) -> dict:
    cfg = settings.ai.model_copy(update={"chat_model": model, "keep_alive": "5m"})
    p = OllamaProvider(cfg)
    metas: list[T.TaskMeta] = []
    scores: dict[str, list[float]] = {k: [] for k in ("classify", "entities", "facts", "citations", "uncertainty", "relationships",
                                                      "consolidation", "rag_answerable", "rag_refusal", "summary", "metadata")}
    errors: list[str] = []

    def track(res):
        obj, meta = res
        metas.append(meta)
        if obj is None:
            errors.append(meta.error or "invalid")
        return obj

    # warm-up (load the model; not timed)
    t0 = time.monotonic()
    p.chat([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=8, think=False)
    load_s = round(time.monotonic() - t0, 1)
    peak = _mem(p)

    for key, d in D.DOCS.items():
        segs, title = d["segments"], d["title"]
        c = track(T.classify(p, title, segs))
        scores["classify"].append(1.0 if c and c.primary_domain == d["classify"] else 0.0)

        e = track(T.extract_entities(p, title, segs))
        got = [x.name for x in e.entities] if e else []
        gold = d["entities"]
        tp_r = sum(any(_match(g, x) for x in got) for g in gold)
        tp_p = sum(any(_match(g, x) for g in gold) for x in got)
        rec, prec = tp_r / len(gold), (tp_p / len(got) if got else 0.0)
        scores["entities"].append(2 * rec * prec / (rec + prec) if rec + prec else 0.0)

        f = track(T.extract_facts(p, title, gold, segs))
        facts = f.facts if f else []
        text = [x.statement.lower() for x in facts]
        hit = sum(any(any(k in t for k in kws) for t in text) for kws in d["fact_keywords"])
        scores["facts"].append(hit / len(d["fact_keywords"]))
        valid_ids = {s.id for s in segs}
        if facts:
            scores["citations"].append(sum(x.segment_id in valid_ids for x in facts) / len(facts))
        else:
            scores["citations"].append(0.0)
        if d.get("uncertain_keyword"):
            ks = [x for x in facts if d["uncertain_keyword"] in x.statement.lower() and "kyoto" in x.statement.lower()]
            scores["uncertainty"].append(1.0 if ks and all(x.basis in ("uncertain", "inferred") for x in ks) else 0.0)

        r = track(T.extract_relationships(p, title, gold, segs)) if d["rels"] else None
        if d["rels"]:
            got_r = [(x.subject, x.object) for x in r.relationships] if r else []
            hit_r = sum(any((_match(a, s) and _match(b, o)) or (_match(a, o) and _match(b, s)) for s, o in got_r) for a, b in d["rels"])
            scores["relationships"].append(hit_r / len(d["rels"]))

        if key in ("bif", "decision", "hotel"):
            s = track(T.summarize(p, title, segs))
            scores["summary"].append(1.0 if s and len(s.summary.split()) <= 90 and s.key_points else 0.0)
            m = track(T.generate_metadata(p, title, segs))
            scores["metadata"].append(1.0 if m and m.tags and m.summary else 0.0)
        log(f"  [{model}] doc {key} done")

    for existing, new, gold_rel in D.CONSOLIDATION:
        j = track(T.judge_consolidation(p, "subject", existing, new))
        scores["consolidation"].append(1.0 if j and j.relation == gold_rel else 0.0)
    log(f"  [{model}] consolidation done")

    for q, ev, kws in D.RAG:
        a = track(T.answer_question(p, q, ev))
        if kws is None:
            scores["rag_refusal"].append(1.0 if a and a.insufficient_evidence else 0.0)
        else:
            ok = bool(a and not a.insufficient_evidence and any(k in a.answer.lower() for k in kws) and a.citations)
            scores["rag_answerable"].append(1.0 if ok else 0.0)
    log(f"  [{model}] rag done")

    peak2 = _mem(p)
    avg = lambda xs: round(statistics.mean(xs), 3) if xs else 0.0  # noqa: E731
    secs = [m.seconds for m in metas]
    toks = [m.output_tokens for m in metas]
    total_tok, total_s = sum(toks), sum(secs)
    result = {
        "model": model,
        "calls": len(metas),
        "json_valid_first_try": round(sum(m.valid_first_try for m in metas) / len(metas), 3),
        "json_valid_after_repair": round(sum(1 for m in metas if m.error is None) / len(metas), 3),
        "scores": {k: avg(v) for k, v in scores.items()},
        "latency_s_mean_per_call": round(statistics.mean(secs), 2),
        "latency_s_p95": round(sorted(secs)[int(len(secs) * 0.95) - 1], 2),
        "tokens_per_second": round(total_tok / total_s, 1) if total_s else 0.0,
        "load_seconds": load_s,
        "memory": {"model_loaded_mb": max(peak["model_mb"], peak2["model_mb"]), "ollama_rss_mb": max(peak["ollama_rss_mb"], peak2["ollama_rss_mb"])},
        "errors": errors[:5],
    }
    s = result["scores"]
    # quality composite (weights reflect Brain priorities: faithful facts, correct consolidation, honest refusals, valid JSON)
    result["quality"] = round(0.15 * result["json_valid_first_try"] + 0.15 * s["entities"] + 0.20 * s["facts"] + 0.05 * s["citations"]
                              + 0.05 * s["uncertainty"] + 0.10 * s["relationships"] + 0.15 * s["consolidation"]
                              + 0.075 * s["rag_answerable"] + 0.075 * s["rag_refusal"] + 0.025 * s["classify"] + 0.025 * s["summary"], 3)
    p.unload()
    return result


def run_benchmark(settings: Settings, models: list[str], out_dir: Path, log=print) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for m in models:
        log(f"benchmarking {m} ...")
        try:
            results.append(bench_model(settings, m, log))
        except ProviderUnavailable as e:
            results.append({"model": m, "error": str(e)})
        (out_dir / "benchmark.json").write_text(json.dumps(results, indent=2))
    return results
