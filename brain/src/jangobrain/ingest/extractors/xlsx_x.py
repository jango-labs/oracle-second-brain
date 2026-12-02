from __future__ import annotations

from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

from ..models import ExtractionError, NormalizedDocument, Segment
from . import register

BLOCK_ROWS = 25


def _cell(v) -> str:
    return "" if v is None else str(v).strip()


def extract_xlsx(path: Path, settings) -> NormalizedDocument:
    try:
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise ExtractionError(f"unreadable XLSX: {e}") from e
    doc = NormalizedDocument(title=path.stem, extractor="xlsx",
                             author=wb.properties.creator if wb.properties else None)
    for ws in wb.worksheets:
        header: list[str] = []
        block: list[str] = []
        start = None
        last = 1
        width = 1
        first_row = None

        def emit():
            if block:
                head = [" | ".join(header)] if header and start != first_row else []
                doc.segments.append(Segment(kind="rows", text="\n".join(head + block), sheet=ws.title,
                                            locator=f"{ws.title}!A{start}:{get_column_letter(width)}{last}"))

        for r_idx, row in enumerate(ws.iter_rows(values_only=True), 1):
            vals = [_cell(v) for v in row]
            if not any(vals):
                continue
            width = max(width, len(vals))
            if first_row is None:
                first_row, header = r_idx, vals
                line = " | ".join(vals)
            else:
                line = " | ".join(f"{h}: {v}" if h else v for h, v in zip(header, vals) if v)
            if start is None:
                start = r_idx
            block.append(line)
            last = r_idx
            if len(block) >= BLOCK_ROWS:
                emit()
                block, start = [], None
        emit()
    wb.close()
    if not doc.segments:
        doc.warnings.append("workbook has no data")
    return doc


register([".xlsx"], "xlsx", extract_xlsx)
