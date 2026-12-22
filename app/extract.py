"""Local text extraction for archive documents. Never writes into archive/."""

from __future__ import annotations

import hashlib
import re
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import config
from paths import OCR_CACHE
from rag import ingest

SUPPORTED = {
    ".pdf",
    ".docx",
    ".dotx",
    ".txt",
    ".md",
    ".csv",
    ".xls",
    ".xlsx",
    ".djvu",
    ".djv",
    ".eml",
    ".msg",
}


_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_extracted_text(text: str) -> str:
    """Drop NUL and other non-text controls. Keep letters, newlines, and tabs."""
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CONTROL_RE.sub("", cleaned)
    return cleaned.strip()


def extract_text(path: Path) -> str:
    return "\n".join(part["text"] for part in extract_pages(path) if part.get("text"))


def extract_pages(path: Path) -> list[dict]:
    """Return [{'page': int|None, 'text': str}]. Page is set for PDF and DjVu."""
    return _clean_pages(_extract_pages_raw(path))


def _extract_pages_raw(path: Path) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf_pages(path)
    if suffix in {".djvu", ".djv"}:
        return _normalize_pages(ingest.extract_djvu_pages(path, use_docling=config.USE_DOCLING))
    if suffix == ".eml":
        return _normalize_pages(ingest.extract_eml(path), keep_page=False)
    if suffix == ".msg":
        return _normalize_pages(ingest.extract_msg(path), keep_page=False)
    if suffix in {".docx", ".dotx"}:
        rich = _normalize_pages(ingest.extract_docx_rich(path), keep_page=False)
        if rich:
            return rich
        text = clean_extracted_text(_extract_docx(path))
        return [{"page": None, "text": text}] if text else []
    text = ""
    if suffix in {".txt", ".md", ".csv"}:
        text = _extract_plain(path)
    elif suffix == ".xlsx":
        text = _extract_xlsx(path)
    elif suffix == ".xls":
        text = _extract_xls(path)
    text = clean_extracted_text(text)
    return [{"page": None, "text": text}] if text else []


def _clean_pages(pages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for part in pages or []:
        text = clean_extracted_text(part.get("text") or "")
        if not text:
            continue
        cleaned = dict(part)
        cleaned["text"] = text
        out.append(cleaned)
    return out


def _normalize_pages(pages: list[dict], *, keep_page: bool = True) -> list[dict]:
    out: list[dict] = []
    for part in pages or []:
        text = clean_extracted_text(part.get("text") or "")
        if not text:
            continue
        page = part.get("page", part.get("page_num"))
        out.append(
            {
                "page": page if keep_page and isinstance(page, int) else None,
                "text": text,
            }
        )
    return out


def _extract_plain(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8", "cp1251", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _pdftotext(path: Path) -> str:
    try:
        result = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
            capture_output=True,
            timeout=120,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.decode("utf-8", errors="replace")


def _ocr_pdf_to_cache(path: Path) -> Path | None:
    OCR_CACHE.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{path.resolve()}:{path.stat().st_mtime_ns}:{path.stat().st_size}".encode()).hexdigest()[:16]
    out = OCR_CACHE / f"{digest}.pdf"
    if out.exists() and out.stat().st_size > 0:
        return out
    try:
        result = subprocess.run(
            [
                "ocrmypdf",
                "--language",
                "rus+eng",
                "--output-type",
                "pdf",
                "--skip-text",
                "--optimize",
                "0",
                "--jobs",
                "1",
                "--quiet",
                str(path),
                str(out),
            ],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0 and out.exists():
        return out
    return None


def _pages_from_pdftotext(text: str) -> list[dict]:
    raw_pages = (text or "").split("\f")
    pages = []
    for i, page_text in enumerate(raw_pages, start=1):
        cleaned = page_text.strip()
        if cleaned:
            pages.append({"page": i, "text": cleaned})
    return pages


def _live_pdf_pages(path: Path) -> list[dict]:
    text = _pdftotext(path)
    if len(text.strip()) >= 50:
        pages = _pages_from_pdftotext(text)
        return pages or ([{"page": 1, "text": text.strip()}] if text.strip() else [])
    ocr_path = _ocr_pdf_to_cache(path)
    if ocr_path is None:
        return _pages_from_pdftotext(text)
    ocr_text = _pdftotext(ocr_path) or text
    pages = _pages_from_pdftotext(ocr_text)
    return pages or ([{"page": 1, "text": ocr_text.strip()}] if ocr_text.strip() else [])


def _extract_pdf_pages(path: Path) -> list[dict]:
    pages: list[dict] = []
    if config.USE_DOCLING:
        pages = _normalize_pages(ingest.extract_pdf_docling(path))
    if not pages:
        pages = _live_pdf_pages(path)
        if pages and config.FIGURE_OCR_ENABLED:
            as_old = [{"page_num": part["page"] or 1, "text": part["text"]} for part in pages]
            enriched = ingest._enrich_pdf_pages(path, as_old)
            pages = _normalize_pages(enriched)
    elif config.TABLE_ROWS_INLINE:
        from rag import table_extract

        for part in pages:
            part["text"] = table_extract.append_row_docs_block(
                part["text"],
                {"file_name": path.name, "page_num": part.get("page")},
                max_rows=config.TABLE_ROWS_INLINE_MAX,
            )
    return pages


def _extract_docx(path: Path) -> str:
    try:
        from docx import Document

        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        text = "\n".join(parts).strip()
        if text:
            return text
    except Exception:
        pass
    return _extract_ooxml_fallback(path)


def _extract_ooxml_fallback(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml")
    except Exception:
        return ""
    root = ET.fromstring(xml)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    texts = [node.text for node in root.findall(".//w:t", ns) if node.text]
    return "\n".join(texts)


def _extract_xlsx(path: Path) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    parts: list[str] = []
    try:
        for sheet in wb.sheetnames:
            ws = wb[sheet]
            parts.append(f"Лист: {sheet}")
            for row in ws.iter_rows(values_only=True):
                cells = ["" if c is None else str(c) for c in row]
                if any(c.strip() for c in cells):
                    parts.append(" | ".join(cells))
    finally:
        wb.close()
    return "\n".join(parts)


def _extract_xls(path: Path) -> str:
    import xlrd

    wb = xlrd.open_workbook(str(path))
    parts: list[str] = []
    for sheet in wb.sheets():
        parts.append(f"Лист: {sheet.name}")
        for i in range(sheet.nrows):
            cells = ["" if c.value in ("", None) else str(c.value) for c in sheet.row(i)]
            if any(str(c).strip() for c in cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)
