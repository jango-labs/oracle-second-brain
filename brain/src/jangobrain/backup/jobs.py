from __future__ import annotations

from ..worker.handlers import JobContext, register
from . import snapshot as S


@register("backup.snapshot")
def snapshot_job(ctx: JobContext, payload: dict) -> dict:
    man = S.take_snapshot(ctx.settings, payload.get("label", "scheduled"), payload.get("originals", "manifest"))
    ver = S.verify_snapshot(ctx.settings, man["id"])
    if not ver["ok"]:
        raise RuntimeError(f"snapshot {man['id']} failed verification: {ver['problems'][:2]}")
    return {"id": man["id"], "verified": True, "pruned": S.prune(ctx.settings)}
