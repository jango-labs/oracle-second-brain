"""Worker job: watch the forwarding mailbox (read-only)."""
from __future__ import annotations

from ..secrets import default_secret_store
from ..sources import SourceRepository
from ..worker.handlers import JobContext, register
from .hub import Connectors


@register("email.poll")
def email_poll(ctx: JobContext, payload: dict) -> dict:
    hub = Connectors(ctx.settings, default_secret_store())
    return hub.poll_forwarded(SourceRepository(ctx.settings, ctx.conn))
