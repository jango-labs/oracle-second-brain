"""Builders for synthetic test documents (no personal data)."""
from __future__ import annotations

from pathlib import Path


def make_pdf(path: Path, pages: list[str]) -> Path:
    """Minimal valid text PDF, one string per page."""
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + i * 2} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_id = 3 + n * 2
    for i, text in enumerate(pages):
        content = f"BT /F1 14 Tf 72 720 Td ({text.replace('(', '[').replace(')', ']')}) Tj ET".encode()
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + i * 2} 0 R "
                    f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


def make_text_image(path: Path, text: str) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    im = Image.new("RGB", (1000, 220), "white")
    ImageDraw.Draw(im).text((30, 70), text, fill="black", font=ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 52))
    im.save(path)
    return path


def make_scanned_pdf(path: Path, text: str) -> Path:
    from PIL import Image

    img = make_text_image(path.with_suffix(".png"), text)
    Image.open(img).save(path, "PDF")
    return path


def make_docx(path: Path) -> Path:
    import docx

    d = docx.Document()
    d.core_properties.title = "Synthetic Field Guide"
    d.core_properties.author = "Test Author"
    d.add_heading("Birds in Flight", 1)
    d.add_paragraph("Use continuous autofocus for erratic flight paths.")
    d.add_heading("Exposure", 2)
    d.add_paragraph("Shutter speed of 1/2000s freezes small birds.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "Bird", "Speed", "Heron", "1/1600"
    d.save(path)
    return path


def make_pptx(path: Path) -> Path:
    from pptx import Presentation

    p = Presentation()
    s1 = p.slides.add_slide(p.slide_layouts[1])
    s1.shapes.title.text = "Panning basics"
    s1.placeholders[1].text = "Pan with the subject at constant speed"
    s1.notes_slide.notes_text_frame.text = "Mention 1/250s for wing blur"
    s2 = p.slides.add_slide(p.slide_layouts[1])
    s2.shapes.title.text = "Autofocus"
    s2.placeholders[1].text = "Back-button focus"
    p.save(path)
    return path


def make_xlsx(path: Path) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Lenses"
    ws.append(["Lens", "Focal", "Owned"])
    ws.append(["Synthetic 600mm", 600, "yes"])
    ws.append(["Synthetic 100-400", 400, "no"])
    ws2 = wb.create_sheet("Notes")
    ws2.append(["Note"])
    ws2.append(["Rent the long lens for marsh weekend"])
    wb.save(path)
    return path
