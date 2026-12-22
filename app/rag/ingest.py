"""Document extraction adapted from KONTUR-PF rag/ingest.py.

The Chroma/FTS writer, ACL classification, and sentence-transformers index
from the old ingest pipeline are not used. The current assistant still stores
chunks in SQLite. This module keeps the old extractors: Docling PDF tables,
eml/msg, and the DjVu Docling scan path.
"""

from __future__ import annotations

import ctypes
import gc
import logging
import re
import subprocess
from pathlib import Path

import config
from rag import djvu_extract, figure_extract, table_extract

logger = logging.getLogger("ingest")


def _clean_text(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text or "")
    text = re.sub(r" {2,}", " ", text)
    return text.strip()


def _text_to_pages(text: str, filename: str, page_size: int = 2000) -> list[dict]:
    text = _clean_text(text)
    if not text:
        return []
    pages: list[dict] = []
    page_num = 1
    start = 0
    while start < len(text):
        end = start + page_size
        if end < len(text):
            newline_pos = text.rfind("\n", start, end)
            if newline_pos > start + page_size // 2:
                end = newline_pos
        chunk = text[start:end].strip()
        if chunk:
            pages.append({"page_num": page_num, "text": chunk})
            page_num += 1
        start = end
    return pages


def _is_ocrmypdf_available() -> bool:
    try:
        result = subprocess.run(["ocrmypdf", "--version"], capture_output=True, text=True, timeout=5)
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _run_ocr_on_pdf(path: Path, timeout_s: int = 600) -> Path | None:
    ocr_path = path.with_stem(path.stem + "_ocr")
    if ocr_path.exists():
        return ocr_path
    cmd = [
        "ocrmypdf",
        "--language",
        "rus+eng",
        "--output-type",
        "pdf",
        "--skip-big",
        str(config.OCR_PDF_SKIP_BIG),
        "--optimize",
        "0",
        "--jobs",
        str(max(1, config.OCR_PDF_JOBS)),
        "--quiet",
    ]
    if config.OCR_PDF_DESKEW:
        cmd.append("--deskew")
    if config.OCR_PDF_ROTATE:
        cmd.append("--rotate-pages")
    if config.OCR_PDF_CLEAN:
        cmd.append("--clean")
    cmd += [str(path), str(ocr_path)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        if result.returncode == 0 and ocr_path.exists():
            return ocr_path
        logger.error("ocrmypdf failed for '%s': %s", path.name, (result.stderr or "")[:300])
        return None
    except subprocess.TimeoutExpired:
        logger.error("OCR timeout for '%s'", path.name)
        return None
    except FileNotFoundError:
        logger.error("ocrmypdf is not installed")
        return None


def _pdf_has_text(path: Path, sample_pages: int = 3) -> bool:
    try:
        import fitz
    except ImportError:
        return False
    try:
        doc = fitz.open(str(path))
        total_chars = sum(len(doc[i].get_text("text").strip()) for i in range(min(sample_pages, len(doc))))
        doc.close()
        return total_chars >= 50
    except Exception:
        return False


def _enrich_pdf_pages(path: Path, pages: list[dict]) -> list[dict]:
    if not pages or not config.FIGURE_OCR_ENABLED:
        return pages
    try:
        hits = figure_extract.extract_pdf_figures(
            path,
            max_figures=config.FIGURE_OCR_MAX,
            min_side=config.FIGURE_OCR_MIN_SIDE,
            lang=config.FIGURE_OCR_LANG,
            do_ocr=True,
        )
        return figure_extract.append_figures_to_pages(pages, hits)
    except Exception as exc:
        logger.warning("PDF figures '%s': %s", path.name, exc)
        return pages


def extract_pdf_fitz(path: Path) -> list[dict]:
    """PDF text via PyMuPDF, with figure captions. OCR scans first."""
    source = path
    if not _pdf_has_text(path):
        if path.stem.endswith("_ocr"):
            return []
        if _is_ocrmypdf_available():
            ocr_path = _run_ocr_on_pdf(path)
            if ocr_path is not None:
                return extract_pdf_fitz(ocr_path)
        return []
    pages: list[dict] = []
    try:
        import fitz

        doc = fitz.open(str(source))
        for page_num, page in enumerate(doc, start=1):
            text = _clean_text(page.get_text("text"))
            if text:
                pages.append({"page_num": page_num, "text": text})
        doc.close()
    except Exception as exc:
        logger.error("PDF '%s': %s", path.name, exc)
        return []
    return _enrich_pdf_pages(path, pages)


_docling_converter = None
_docling_files_since_recycle = 0
_TOC_DOT_LEADER = re.compile(r"\.{4,}|(?:\.\s){3,}")


def _get_docling_converter():
    global _docling_converter
    if _docling_converter is not None:
        return _docling_converter
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ImportError:
        logger.error("Docling is not installed")
        return None
    opts = PdfPipelineOptions()
    opts.do_ocr = False
    _docling_converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    return _docling_converter


def _flatten_toc_tables(md: str) -> str:
    if "|" not in md or not _TOC_DOT_LEADER.search(md):
        return md
    lines = md.split("\n")
    out: list[str] = []
    block: list[str] = []

    def flush(blk: list[str]) -> list[str]:
        if not blk:
            return []
        rows = [line for line in blk if line.lstrip().startswith("|")]
        seps = [line for line in rows if set(line.strip()) <= set("|-: ")]
        content = [line for line in rows if line not in seps]
        toc_like = sum(1 for line in content if _TOC_DOT_LEADER.search(line))
        if content and toc_like / len(content) >= 0.5:
            flat: list[str] = []
            for line in content:
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                txt = " ".join(c for c in cells if c)
                txt = _TOC_DOT_LEADER.sub(" ", txt)
                txt = re.sub(r"\s{2,}", " ", txt).strip()
                if txt:
                    flat.append(txt)
            return flat
        return blk

    for line in lines:
        if line.lstrip().startswith("|"):
            block.append(line)
        else:
            out.extend(flush(block))
            block = []
            out.append(line)
    out.extend(flush(block))
    return "\n".join(out)


def _docling_trim() -> None:
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass


def _docling_doc_to_pages(doc, path_name: str) -> list[dict]:
    out: list[dict] = []
    page_nos = sorted(doc.pages.keys()) if getattr(doc, "pages", None) else []
    for pno in page_nos:
        try:
            md = _flatten_toc_tables(_clean_text(doc.export_to_markdown(page_no=pno)))
        except Exception as exc:
            logger.warning("Docling page %s '%s': %s", pno, path_name, exc)
            continue
        if md.strip():
            out.append({"page_num": pno, "text": md})
    out.sort(key=lambda item: item["page_num"])
    return out


def extract_pdf_docling(path: Path) -> list[dict]:
    """PDF pages through Docling so tables stay structured."""
    global _docling_converter, _docling_files_since_recycle
    try:
        import fitz

        doc = fitz.open(str(path))
        n_pages = doc.page_count
        doc.close()
    except Exception:
        n_pages = 0

    if _get_docling_converter() is None:
        return []
    try:
        pages_out: list[dict] = []
        if n_pages > config.DOCLING_MAX_PAGES:
            window = config.DOCLING_WINDOW_PAGES
            for start in range(1, n_pages + 1, window):
                end = min(start + window - 1, n_pages)
                converter = _get_docling_converter()
                if converter is None:
                    break
                result = converter.convert(str(path), page_range=(start, end))
                pages_out.extend(_docling_doc_to_pages(result.document, path.name))
                del result
                _docling_files_since_recycle += 1
                if _docling_files_since_recycle >= config.DOCLING_CONVERTER_RECYCLE_EVERY:
                    _docling_converter = None
                    _docling_files_since_recycle = 0
                _docling_trim()
        else:
            converter = _get_docling_converter()
            result = converter.convert(str(path))
            pages_out = _docling_doc_to_pages(result.document, path.name)
            if not pages_out:
                md = _flatten_toc_tables(_clean_text(result.document.export_to_markdown()))
                if md.strip():
                    pages_out = [{"page_num": 1, "text": md}]
            del result
        if not pages_out:
            return extract_pdf_fitz(path)
        return _enrich_pdf_pages(path, pages_out)
    except Exception as exc:
        logger.error("Docling '%s': %s", path.name, exc)
        return extract_pdf_fitz(path)
    finally:
        _docling_files_since_recycle += 1
        if _docling_files_since_recycle >= config.DOCLING_CONVERTER_RECYCLE_EVERY:
            _docling_converter = None
            _docling_files_since_recycle = 0
        _docling_trim()


def extract_docx_rich(path: Path) -> list[dict]:
    try:
        from docx import Document

        doc = Document(str(path))
        full_text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        for gfm in table_extract.docx_tables_as_gfm(path):
            full_text += "\n\n" + gfm
        pages = _text_to_pages(full_text, path.name)
        if config.FIGURE_OCR_ENABLED:
            hits = figure_extract.extract_docx_figures(
                path,
                max_figures=config.FIGURE_OCR_MAX,
                min_side=config.FIGURE_OCR_MIN_SIDE,
                lang=config.FIGURE_OCR_LANG,
                do_ocr=True,
            )
            pages = figure_extract.append_figures_to_pages(pages, hits)
        if config.TABLE_ROWS_INLINE:
            for page in pages:
                page["text"] = table_extract.append_row_docs_block(
                    page.get("text") or "",
                    {"file_name": path.name, "page_num": page.get("page_num")},
                    max_rows=config.TABLE_ROWS_INLINE_MAX,
                )
        return pages
    except Exception as exc:
        logger.error("DOCX '%s': %s", path.name, exc)
        return []


def extract_eml(path: Path) -> list[dict]:
    try:
        from email import policy
        from email.parser import BytesParser

        with open(path, "rb") as fh:
            msg = BytesParser(policy=policy.default).parse(fh)
        header = (
            f"От: {msg.get('from', '')}\nКому: {msg.get('to', '')}\n"
            f"Тема: {msg.get('subject', '')}\nДата: {msg.get('date', '')}"
        )
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        if body is not None and body.get_content_type() == "text/html":
            text = re.sub(r"<[^>]+>", " ", text)
        return _text_to_pages(header + "\n\n" + text, path.name)
    except Exception as exc:
        logger.error("EML '%s': %s", path.name, exc)
        return []


def extract_msg(path: Path) -> list[dict]:
    try:
        import extract_msg as msg_lib
    except ImportError:
        logger.error("extract-msg is not installed")
        return []
    try:
        message = msg_lib.Message(str(path))
        header = (
            f"От: {message.sender or ''}\nКому: {message.to or ''}\n"
            f"Тема: {message.subject or ''}\nДата: {message.date or ''}"
        )
        text = message.body or ""
        message.close()
        return _text_to_pages(header + "\n\n" + text, path.name)
    except Exception as exc:
        logger.error("MSG '%s': %s", path.name, exc)
        return []


def _useful_text(pages: list[dict]) -> str:
    text = "\n".join((part.get("text") or "") for part in pages or [])
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    return re.sub(r"\s+", " ", text).strip()


def extract_djvu_pages(path: Path, *, use_docling: bool) -> list[dict]:
    if use_docling:
        pages = djvu_extract.extract_djvu_docling(
            path,
            run_ocr_on_pdf=_run_ocr_on_pdf,
            extract_pdf_docling=extract_pdf_docling,
        )
        # A scan can come back as an image placeholder with no words.
        if len(_useful_text(pages)) >= 20:
            return pages
    return djvu_extract.extract_djvu(path)
