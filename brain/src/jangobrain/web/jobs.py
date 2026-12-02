"""web.capture job: URL -> clean snapshot / transcript -> source repository (-> normal ingestion)."""
from __future__ import annotations

import logging
import uuid
from urllib.parse import urlparse, urlunparse

from .. import review
from ..sources import SourceRepository
from ..worker.handlers import JobContext, NoRetry, on_final_failure, register
from . import fetch as F
from . import snapshot as S
from . import video as V

log = logging.getLogger("jangobrain.web")


def canonical(url: str) -> str:
    p = urlparse(url.strip())
    return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path or "/", "", p.query, ""))


def _capture(ctx: JobContext, text: str, title: str, url: str, user_context: str | None, channel: str, filename: str, hint: str):
    repo = SourceRepository(ctx.settings, ctx.conn)
    ctx.settings.temp_dir.mkdir(parents=True, exist_ok=True)
    tmp = ctx.settings.temp_dir / f"{uuid.uuid4().hex}.md"
    tmp.write_text(text, encoding="utf-8")
    try:
        prev = ctx.conn.execute("SELECT source_id FROM sources WHERE original_location=? ORDER BY captured_at DESC LIMIT 1", (url,)).fetchone()
        res = repo.capture_file(tmp, title=title, original_location=url, user_context=user_context, channel=channel, hint=hint,
                                filename=filename, previous_version_of=prev["source_id"] if prev else None)
        if res.duplicate and prev is None:
            pass
        return res
    finally:
        tmp.unlink(missing_ok=True)


@register("web.capture")
def web_capture(ctx: JobContext, payload: dict) -> dict:
    url, kind = canonical(payload["url"]), payload.get("kind", "auto")
    ctx_text, channel = payload.get("user_context"), payload.get("channel", "api")
    try:
        if kind == "video" or (kind == "auto" and V.is_video_url(url)):
            F.assert_public(url)
            try:
                info = V.extract_info(url)
            except V.VideoUnavailable as e:
                raise NoRetry(f"video metadata unavailable: {e}") from e
            kindc, lang, track = V._pick_caption(info)
            transcript, err = None, None
            if track:
                try:
                    transcript = V.fetch_transcript(track) or None
                except Exception as e:  # noqa: BLE001 - captions are optional; never fabricate
                    err = f"caption download failed ({type(e).__name__})"
            else:
                err = "the video has no captions"
            md, meta = V.build_video_snapshot(url, info, transcript, kindc, lang, err)
            res = _capture(ctx, md, meta["title"], url, ctx_text, channel, f"{S.slug(meta['title'])}.md", "video")
            if not transcript:
                review.create_item(ctx.conn, "transcript_unavailable", meta["title"], f"{err}. Metadata and description were saved; nothing was invented.",
                                   source_id=res.source_id, payload={"url": url})
            return {"source_id": res.source_id, "duplicate": res.duplicate, "kind": "video", "transcript": bool(transcript)}
        body, ctype, final = F.fetch(url)
        if ctype in ("application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "image/heic"):
            ext = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp", "image/heic": ".heic"}[ctype]
            name = (urlparse(final).path.rsplit("/", 1)[-1] or "download") if urlparse(final).path.lower().endswith(ext) else f"download{ext}"
            ctx.settings.temp_dir.mkdir(parents=True, exist_ok=True)
            tmp = ctx.settings.temp_dir / f"{uuid.uuid4().hex}{ext}"
            tmp.write_bytes(body)
            try:
                res = SourceRepository(ctx.settings, ctx.conn).capture_file(tmp, original_location=final, user_context=ctx_text, channel=channel, filename=name)
            finally:
                tmp.unlink(missing_ok=True)
            return {"source_id": res.source_id, "duplicate": res.duplicate, "kind": "file"}
        if ctype not in ("text/html", "application/xhtml+xml", "text/plain", ""):
            raise NoRetry(f"unsupported content type {ctype!r}")
        md, meta = S.build_snapshot(body, final)
        res = _capture(ctx, md, meta["title"], final, ctx_text, channel, f"{S.slug(meta['title'])}.md", "web")
        return {"source_id": res.source_id, "duplicate": res.duplicate, "kind": "web", "title": meta["title"]}
    except F.FetchError as e:
        raise NoRetry(str(e)) from e
    except S.NoReadableContent as e:
        raise NoRetry(str(e)) from e


@on_final_failure("web.capture")
def web_capture_failed(ctx: JobContext, payload: dict, error: str) -> None:
    review.create_item(ctx.conn, "capture_failed", payload.get("url", "?")[:120], f"The URL could not be captured: {error}",
                       payload={"url": payload.get("url"), "user_context": payload.get("user_context"), "error": error})
