from __future__ import annotations

import email
import re
from email import policy
from email.utils import parsedate_to_datetime
from pathlib import Path

from bs4 import BeautifulSoup

from ..models import ExtractionError, NormalizedDocument, Segment
from . import register


def extract_eml(path: Path, settings) -> NormalizedDocument:
    try:
        msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    except Exception as e:  # noqa: BLE001
        raise ExtractionError(f"unreadable email: {e}") from e
    subject = str(msg["Subject"] or path.stem)
    try:
        sent = parsedate_to_datetime(msg["Date"]).isoformat() if msg["Date"] else None
    except (TypeError, ValueError):
        sent = None
    doc = NormalizedDocument(title=subject, author=str(msg["From"] or "") or None, created=sent, extractor="eml", source_type="email",
                             meta={"to": str(msg["To"] or ""), "message_id": str(msg["Message-ID"] or "")})
    doc.segments.append(Segment(kind="paragraph", locator="email headers",
                                text=f"From: {msg['From']}\nTo: {msg['To']}\nDate: {msg['Date']}\nSubject: {subject}"))
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is not None:
        text = part.get_content()
        if part.get_content_type() == "text/html":
            text = BeautifulSoup(text, "lxml").get_text("\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        for i in range(0, len(text), 1500):
            doc.segments.append(Segment(kind="paragraph", text=text[i:i + 1500], locator="email body" if i == 0 else f"email body (part {i // 1500 + 1})"))
    atts = [p.get_filename() or "attachment" for p in msg.iter_attachments()]
    if atts:
        doc.segments.append(Segment(kind="paragraph", locator="attachments", text="Attachments: " + ", ".join(atts)))
    return doc


register([".eml"], "eml", extract_eml)
