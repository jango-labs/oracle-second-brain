from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from ..models import ExtractionError, NormalizedDocument, Segment
from ..ocr import OcrUnavailable, run_ocr
from . import register

MIN_TEXT_CHARS = 8  # fewer machine-readable characters than this AND an embedded image => scanned page


def _text(v) -> str | None:
    """PDF metadata can be an indirect object or bytes; only a real, non-empty string is a title/author."""
    try:
        v = v.get_object() if hasattr(v, "get_object") else v
    except Exception:  # noqa: BLE001
        return None
    if isinstance(v, bytes):
        v = v.decode("utf-8", "ignore")
    return v.strip() or None if isinstance(v, str) else None


def extract_pdf(path: Path, settings) -> NormalizedDocument:
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("PDF is password-protected")
        info = reader.metadata or {}
        doc = NormalizedDocument(title=_text(info.get("/Title")) or path.stem, author=_text(info.get("/Author")),
                                 created=str(info.get("/CreationDate") or "") or None, extractor="pdf")
        texts, has_image = {}, {}
        for i, page in enumerate(reader.pages, 1):
            try:
                texts[i] = (page.extract_text() or "").strip()
                try:
                    has_image[i] = len(page.images) > 0
                except Exception:  # noqa: BLE001
                    has_image[i] = True  # cannot tell: assume it may be scanned
            except Exception as e:  # noqa: BLE001 - one bad page must not lose the others
                texts[i] = ""
                doc.warnings.append(f"p. {i}: text extraction failed ({type(e).__name__})")
    except PdfReadError as e:
        raise ExtractionError(f"unreadable PDF: {e}") from e
    scanned = [n for n, t in texts.items() if len(t.replace(" ", "")) < MIN_TEXT_CHARS and has_image.get(n, True)]
    ocr_text: dict[int, str] = {}
    if scanned:  # OCR only the pages that need it
        try:
            ocr_text = dict(run_ocr(settings, path, scanned))
            doc.ocr_used = True
        except OcrUnavailable as e:
            doc.warnings.append(f"{len(scanned)} page(s) have no text layer and OCR is unavailable: {e}")
    for n, t in texts.items():
        if n in ocr_text and ocr_text[n].strip():
            doc.segments.append(Segment(kind="ocr", text=ocr_text[n].strip(), page=n, locator=f"p. {n}", meta={"ocr": True}))
        elif t:
            doc.segments.append(Segment(kind="page", text=t, page=n, locator=f"p. {n}"))
    doc.meta["page_count"] = len(texts)
    if not doc.segments:
        doc.warnings.append("no text could be extracted")
    return doc


register([".pdf"], "pdf", extract_pdf)
