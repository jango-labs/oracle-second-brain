"""Video URLs: metadata + legitimately available captions/transcript only. Never downloads media; never invents a transcript."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx
import yaml

VIDEO_HOSTS = ("youtube.com", "youtu.be", "m.youtube.com", "vimeo.com", "player.vimeo.com")
CHUNK_SECONDS = 60


def is_video_url(url: str) -> bool:
    h = (urlparse(url).hostname or "").lower()
    return any(h == v or h.endswith("." + v) for v in VIDEO_HOSTS)


class VideoUnavailable(Exception):
    pass


def extract_info(url: str) -> dict:
    """Metadata via yt-dlp with downloading disabled. Tests replace this function."""
    import yt_dlp

    opts = {"skip_download": True, "quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 30}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        raise VideoUnavailable(f"{type(e).__name__}: {str(e)[:200]}") from e


def _pick_caption(info: dict) -> tuple[str | None, str | None, dict | None]:
    """Prefer human captions over auto-generated; English first."""
    for kind in ("subtitles", "automatic_captions"):
        tracks = info.get(kind) or {}
        langs = [l for l in tracks if l == "en" or l.startswith("en-")] or list(tracks)[:1]
        for lang in langs:
            for fmt in ("json3", "vtt"):
                for t in tracks.get(lang, []):
                    if t.get("ext") == fmt and t.get("url"):
                        return ("human" if kind == "subtitles" else "auto-generated"), lang, t
    return None, None, None


def parse_vtt(text: str) -> list[tuple[float, str]]:
    out, cur_t = [], None
    for line in text.splitlines():
        m = re.match(r"(?:(\d+):)?(\d+):(\d+)[.,](\d+)\s+-->", line)
        if m:
            h, mi, s, ms = (int(m.group(1) or 0), int(m.group(2)), int(m.group(3)), int(m.group(4)))
            cur_t = h * 3600 + mi * 60 + s + ms / 1000
        elif line.strip() and cur_t is not None and not line.startswith(("WEBVTT", "NOTE", "Kind:", "Language:")):
            t = re.sub(r"<[^>]+>", "", line).strip()
            if t and (not out or out[-1][1] != t):
                out.append((cur_t, t))
    return out


def parse_json3(text: str) -> list[tuple[float, str]]:
    out = []
    for ev in json.loads(text).get("events", []):
        segs = "".join(s.get("utf8", "") for s in ev.get("segs", []) or []).strip()
        if segs and "tStartMs" in ev:
            out.append((ev["tStartMs"] / 1000, segs.replace("\n", " ")))
    return out


def fetch_transcript(track: dict, client: httpx.Client | None = None) -> list[tuple[float, str]]:
    c = client or httpx.Client(timeout=30)
    r = c.get(track["url"])
    r.raise_for_status()
    return parse_json3(r.text) if track.get("ext") == "json3" else parse_vtt(r.text)


def hms(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def build_video_snapshot(url: str, info: dict, transcript: list[tuple[float, str]] | None, caption_kind: str | None, lang: str | None,
                         transcript_error: str | None = None) -> tuple[str, dict]:
    status = "available" if transcript else "unavailable"
    fm = {"title": info.get("title") or url, "url": info.get("webpage_url") or url, "source_type": "video",
          "captured_at": datetime.now(UTC).isoformat(timespec="seconds"), "channel": info.get("uploader") or info.get("channel"),
          "date_published": (lambda d: f"{d[:4]}-{d[4:6]}-{d[6:8]}" if d and len(d) == 8 else None)(info.get("upload_date")),
          "duration_seconds": info.get("duration"), "transcript_status": status,
          **({"transcript_kind": caption_kind, "transcript_language": lang} if transcript else {}),
          **({"transcript_note": transcript_error} if transcript_error and not transcript else {})}
    fm = {k: v for k, v in fm.items() if v is not None}
    lines = ["---", yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).rstrip(), "---", "", f"# {fm['title']}", ""]
    if info.get("description"):
        lines += ["## Description", info["description"].strip(), ""]
    if transcript:
        lines += ["## Transcript", f"_Captions ({caption_kind}, {lang}); timestamps are from the video._", ""]
        bucket, buf = None, []
        for t, text in transcript:
            b = int(t // CHUNK_SECONDS) * CHUNK_SECONDS
            if b != bucket:
                if buf:
                    lines += [f"### {hms(bucket)}", " ".join(buf), ""]
                bucket, buf = b, []
            buf.append(text)
        if buf:
            lines += [f"### {hms(bucket)}", " ".join(buf), ""]
    else:
        lines += ["## Transcript", f"_No transcript is available for this video{(': ' + transcript_error) if transcript_error else ''}. "
                  "Nothing has been inferred about its spoken content._", ""]
    return "\n".join(lines), {**fm, "has_transcript": bool(transcript)}
