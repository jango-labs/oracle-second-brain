from __future__ import annotations

from pathlib import Path

from PIL import ExifTags, Image
from pillow_heif import register_heif_opener

from ..models import ExtractionError, NormalizedDocument, Segment
from ..ocr import OcrUnavailable, run_ocr
from . import register

register_heif_opener()
EXIF_KEYS = {"Make", "Model", "LensModel", "DateTimeOriginal", "ExposureTime", "FNumber", "ISOSpeedRatings", "FocalLength"}


def extract_image(path: Path, settings) -> NormalizedDocument:
    try:
        with Image.open(path) as im:
            w, h = im.size
            exif = {}
            raw = im.getexif()
            for tag, val in raw.items():
                name = ExifTags.TAGS.get(tag, str(tag))
                if name in EXIF_KEYS:
                    exif[name] = str(val)
            for tag, val in raw.get_ifd(0x8769).items():  # Exif sub-IFD
                name = ExifTags.TAGS.get(tag, str(tag))
                if name in EXIF_KEYS:
                    exif[name] = str(val)
            has_gps = bool(raw.get_ifd(0x8825))
    except Exception as e:  # noqa: BLE001
        raise ExtractionError(f"unreadable image: {e}") from e
    doc = NormalizedDocument(title=path.stem, source_type="image", extractor="image", created=exif.get("DateTimeOriginal"),
                             meta={"width": w, "height": h, "exif": exif, "has_gps": has_gps})
    try:
        for _, text in run_ocr(settings, path):
            if text.strip():
                doc.segments.append(Segment(kind="ocr", text=text.strip(), locator="image text", meta={"ocr": True}))
        doc.ocr_used = True
        if not doc.segments:
            doc.warnings.append("no text detected in image")
    except OcrUnavailable as e:
        doc.warnings.append(f"OCR unavailable: {e}")
    if exif:
        doc.segments.append(Segment(kind="caption", text="; ".join(f"{k}: {v}" for k, v in exif.items()), locator="image metadata"))
    return doc


register([".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp", ".tif", ".tiff", ".bmp"], "image", extract_image)
