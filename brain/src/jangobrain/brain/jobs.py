"""Worker jobs for indexing and conversation promotion."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from ..ai.base import ProviderUnavailable
from ..ai.provider import get_provider
from ..knowledge.vault import Vault
from ..search.indexer import Indexer
from ..search.store import IndexStore
from ..sources import SourceRepository
from ..worker.handlers import JobContext, register
from .conversations import ConversationStore


@register("index.sync")
def index_sync(ctx: JobContext, payload: dict) -> dict:
    s = ctx.settings
    try:
        provider = get_provider(s)
    except ProviderUnavailable:
        provider = None
    vault = Vault(s.vault_dir) if (s.vault_dir / "_System" / "Schemas").is_dir() else None
    ix = Indexer(s, ctx.conn, IndexStore(s), provider, vault)
    out = ix.rebuild() if payload.get("rebuild") else ix.sync()
    if vault is not None:
        from ..processor.apply import auto_resolve_open
        auto = auto_resolve_open(s, ctx.conn)           # questions that new notes/aliases have made obvious are answered, not asked
        if auto["merged"] or auto["ignored"]:
            out = {**out, "auto_resolved": auto}
    return out


@register("conversation.promote")
def promote(ctx: JobContext, payload: dict) -> dict:
    """Promote durable content from a (non-temporary) conversation: only the USER's messages become a user-authored source,
    which then goes through the normal pipeline (gate, review queue, provenance back to conversation:<id>)."""
    store = ConversationStore(ctx.settings)
    cid = payload["conversation_id"]
    c = store.get(cid)
    if c is None:
        return {"status": "gone"}
    user_msgs = [m for m in c["messages"] if m["role"] == "user"]
    if not user_msgs:
        return {"status": "nothing_to_promote"}
    body = [f"# Conversation: {c['title']}", "", f"_Statements made by the user in conversation {cid}._", ""]
    body += [f"- ({m['created_at'][:10]}) {m['content']}" for m in user_msgs]
    repo = SourceRepository(ctx.settings, ctx.conn)
    res = repo.capture_text("\n".join(body), title=f"Conversation {c['title'][:50]}", original_location=f"conversation:{cid}", channel="conversation")
    store.mark_promoted(cid, res.source_id)
    return {"status": "promoted", "source_id": res.source_id, "duplicate": res.duplicate}
