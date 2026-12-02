"""Worker job handlers for ingestion."""
from __future__ import annotations

from .. import review
from ..sources import SourceRepository
from ..worker.handlers import JobContext, on_final_failure, register
from . import inbox, pipeline


@register("ingest.source")
def ingest_source(ctx: JobContext, payload: dict) -> dict:
    return pipeline.process_source(ctx, payload["source_id"], force=bool(payload.get("force")))


@on_final_failure("ingest.source")
def ingest_failed(ctx: JobContext, payload: dict, error: str) -> None:
    repo = SourceRepository(ctx.settings, ctx.conn)
    row = repo.get(payload["source_id"])
    title = row["title"] if row else payload["source_id"]
    if row and row["processing_state"] not in ("unsupported", "failed"):   # the pipeline already recorded stage + error
        repo.set_state(payload["source_id"], "failed", error)
    review.create_item(ctx.conn, "unsupported_format" if row and row["processing_state"] == "unsupported" else "ingest_failed",
                       title, f"Failed after {ctx.max_attempts} attempt(s): {error}", source_id=payload["source_id"],
                       payload={"error": error, "retry": f"jangobrain sources retry {payload['source_id']}"})


@register("inbox.scan")
def inbox_scan(ctx: JobContext, payload: dict) -> dict:
    repo = SourceRepository(ctx.settings, ctx.conn)
    return {"drop": inbox.scan_drop_folder(ctx.settings, repo), "vault": inbox.scan_vault_inbox(ctx.settings, repo)}
