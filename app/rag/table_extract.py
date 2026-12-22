"""table_extract — markdown / Office table helpers for KONTUR ingest.

Adapted from kms_akn `rag_system/core/table_index.py` (extract_tables / row_docs)
plus GFM emission for DOCX/PPTX so table-aware chunking in ingest.chunk_text
actually sees `|---|` separators (kms_akn Office path only joins cells with ` | `).

No LLM. Docling table dump is best-effort when a DoclingDocument is available.
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger("table_extract")

_SEP_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_MAX_ROW_DOC = 480
_MAX_ROWS_PER_TABLE = 400


def extract_tables(text: str) -> list[tuple[list[str], list[list[str]]]]:
    """[(header, data_rows)] from markdown; skip tables without header/separator."""
    out: list[tuple[list[str], list[list[str]]]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if (
            lines[i].lstrip().startswith("|")
            and i + 1 < len(lines)
            and _SEP_RE.match(lines[i + 1])
        ):
            header = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            rows: list[list[str]] = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                if any(cells):
                    rows.append(cells)
                j += 1
            if header and rows:
                out.append((header, rows[:_MAX_ROWS_PER_TABLE]))
            i = j
        else:
            i += 1
    return out


def row_docs(chunk_text: str, meta: dict) -> list[dict]:
    """Per-row mini-documents (kms_akn table_index.row_docs)."""
    fn = meta.get("file_name", "?")
    page = meta.get("page_num")
    prefix = f"{fn}" + (f", стр. {page}" if page else "")
    docs: list[dict] = []
    for header, rows in extract_tables(chunk_text):
        head_norm = [h.lower() for h in header]
        for r in rows:
            cells = [
                (header[k] if k < len(header) else f"col{k + 1}", v)
                for k, v in enumerate(r)
                if v
            ]
            if len(cells) < 2:
                continue
            if [v.lower() for _, v in cells] == [h for h in head_norm if h]:
                continue
            body = "; ".join(f"{h}: {v}" for h, v in cells if h)
            txt = f"{prefix} — таблица [{' | '.join(h for h in header if h)}]. {body}"
            docs.append(
                {
                    "text": txt[:_MAX_ROW_DOC],
                    "metadata": {
                        "file_name": fn,
                        **({"page_num": page} if page else {}),
                        "kind": "table_row",
                    },
                }
            )
    return docs


def has_markdown_table(text: str) -> bool:
    return bool(extract_tables(text))


def _esc_cell(v: Any) -> str:
    s = "" if v is None else str(v)
    s = s.replace("\n", " ").replace("|", "/").strip()
    return s


def cells_to_gfm(rows: list[list[Any]]) -> str:
    """Build a GFM markdown table from a rectangular cell grid."""
    cleaned = [[_esc_cell(c) for c in row] for row in rows]
    cleaned = [r for r in cleaned if any(r)]
    if not cleaned:
        return ""
    width = max(len(r) for r in cleaned)
    cleaned = [r + [""] * (width - len(r)) for r in cleaned]
    keep = [j for j in range(width) if any(r[j] for r in cleaned)]
    if not keep:
        return ""
    cleaned = [[r[j] for j in keep] for r in cleaned]
    width = len(keep)
    header, body = cleaned[0], cleaned[1:]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * width,
    ]
    for r in body:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def docx_tables_as_gfm(path) -> list[str]:
    """All DOCX tables as GFM markdown strings (document order)."""
    from docx import Document  # noqa: PLC0415

    doc = Document(str(path))
    out: list[str] = []
    for table in doc.tables:
        grid = [[cell.text for cell in row.cells] for row in table.rows]
        gfm = cells_to_gfm(grid)
        if gfm:
            out.append(gfm)
    return out


def pptx_slide_tables_as_gfm(slide) -> list[str]:
    """GFM tables from one pptx slide."""
    out: list[str] = []
    for shape in slide.shapes:
        if not getattr(shape, "has_table", False):
            continue
        grid = [[cell.text for cell in row.cells] for row in shape.table.rows]
        gfm = cells_to_gfm(grid)
        if gfm:
            out.append(gfm)
    return out


def docling_tables_as_gfm(doc) -> list[str]:
    """Best-effort dump of Docling TableItem grids to GFM (when API available)."""
    out: list[str] = []
    try:
        from docling_core.types.doc import TableItem  # noqa: PLC0415
    except ImportError:
        return out
    try:
        items = doc.iterate_items()
    except Exception:
        return out
    for el, _lvl in items:
        if not isinstance(el, TableItem):
            continue
        try:
            data = getattr(el, "data", None)
            grid = getattr(data, "grid", None) if data is not None else None
            if not grid:
                # fallback: export markdown for this item if present
                md = getattr(el, "export_to_markdown", None)
                if callable(md):
                    text = md()
                    if text and extract_tables(text):
                        out.append(text.strip())
                continue
            rows = []
            for row in grid:
                cells = []
                for cell in row:
                    text = getattr(cell, "text", None)
                    if text is None:
                        text = str(cell)
                    cells.append(text)
                rows.append(cells)
            gfm = cells_to_gfm(rows)
            if gfm:
                out.append(gfm)
        except Exception as exc:
            logger.debug("docling table dump skipped: %s", exc)
    return out


def append_row_docs_block(text: str, meta: dict, *, max_rows: int = 40) -> str:
    """Optional: append compact row mini-docs under page text for dense retrieval."""
    docs = row_docs(text, meta)[:max_rows]
    if not docs:
        return text
    block = "\n".join(f"[Строка таблицы] {d['text']}" for d in docs)
    return (text.rstrip() + "\n\n" + block).strip()
