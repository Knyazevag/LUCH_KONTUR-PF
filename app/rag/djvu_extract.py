"""djvu_extract — DjVu → page texts for KONTUR ingest.

Ported from kms_akn `rag_system/core/ingest.py` (DjVu block): djvutxt text
layer, or ddjvu raster + tesseract / ddjvu→PDF→ocrmypdf→Docling for scans.

Offline only. Requires system packages: djvulibre-bin; for OCR also
tesseract-ocr (+ rus/eng), optionally imagemagick and ocrmypdf.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

import config

logger = logging.getLogger("djvu_extract")

PageList = list[dict]
OcrPdfFn = Callable[[Path, int], Path | None]
ExtractPdfFn = Callable[[Path], PageList]


def _clean_text(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r" {2,}", " ", text)
    return text.strip()


def _text_to_pages(text: str, filename: str, page_size: int = 2000) -> PageList:
    text = _clean_text(text)
    if not text:
        return []
    pages: PageList = []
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


def is_djvulibre_available() -> bool:
    """True if djvutxt (djvulibre-bin) is on PATH."""
    try:
        subprocess.run(["djvutxt", "--help"], capture_output=True, timeout=5)
        return True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def page_count(path: Path) -> int:
    try:
        r = subprocess.run(
            ["djvused", str(path), "-e", "n"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return int(r.stdout.strip()) if r.returncode == 0 else 0
    except Exception:
        return 0


def has_text(path: Path, sample_pages: int = 3) -> bool:
    """True if first pages yield ≥50 chars via djvutxt."""
    total = page_count(path)
    pages_to_check = min(sample_pages, total) if total else sample_pages
    total_chars = 0
    for p in range(1, pages_to_check + 1):
        try:
            r = subprocess.run(
                ["djvutxt", f"--page={p}", str(path)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if r.returncode == 0:
                total_chars += len(r.stdout.strip())
        except Exception:
            pass
    return total_chars >= 50


def extract_text_layer(path: Path) -> PageList:
    """Per-page djvutxt; whole-file fallback if page count unknown."""
    total = page_count(path)
    if total == 0:
        try:
            r = subprocess.run(
                ["djvutxt", str(path)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if r.returncode == 0 and r.stdout.strip():
                logger.info("DjVu: текстовый слой извлечён целиком из '%s'", path.name)
                return _text_to_pages(r.stdout, path.name)
        except Exception as exc:
            logger.error("DjVu djvutxt (целиком) '%s': %s", path.name, exc)
        return []

    pages: PageList = []
    for p in range(1, total + 1):
        try:
            r = subprocess.run(
                ["djvutxt", f"--page={p}", str(path)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if r.returncode == 0:
                text = _clean_text(r.stdout)
                if text:
                    pages.append({"page_num": p, "text": text})
        except subprocess.TimeoutExpired:
            logger.warning("DjVu: timeout на странице %s '%s'", p, path.name)
        except Exception as exc:
            logger.warning("DjVu: ошибка страницы %s '%s': %s", p, path.name, exc)
    logger.info("DjVu: текстовый слой — %s/%s страниц из '%s'", len(pages), total, path.name)
    return pages


def _tessdata_args() -> list[str]:
    if not getattr(config, "OCR_USE_BEST", False):
        return []
    best_dir = getattr(config, "TESSDATA_BEST_DIR", None)
    if best_dir and (Path(best_dir) / "rus.traineddata").exists():
        return ["--tessdata-dir", str(best_dir)]
    return []


def _ocr_cache_path(path: Path, tag: str = "") -> Path:
    try:
        st = path.stat()
        key = f"{path.name}:{st.st_size}:{int(st.st_mtime)}:{tag}"
    except OSError:
        key = f"{path.name}:{tag}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return Path(config.OCR_CACHE_DIR) / f"{digest}.json"


def load_ocr_cache(path: Path, tag: str = "") -> PageList | None:
    cache = _ocr_cache_path(path, tag)
    if not cache.exists():
        return None
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        pages = data.get("pages")
        if isinstance(pages, list) and pages:
            logger.info(
                "DjVu OCR: кеш-хит '%s' (%s стр.) — OCR не запускаю.",
                path.name,
                len(pages),
            )
            return pages
    except (ValueError, OSError) as exc:
        logger.warning("DjVu OCR: битый кеш %s: %s", cache.name, exc)
    return None


def save_ocr_cache(path: Path, pages: PageList, tag: str = "") -> None:
    if not pages:
        return
    try:
        cache_dir = Path(config.OCR_CACHE_DIR)
        cache_dir.mkdir(parents=True, exist_ok=True)
        st = path.stat()
        payload = {
            "name": path.name,
            "size": st.st_size,
            "mtime": int(st.st_mtime),
            "pages": pages,
        }
        cache = _ocr_cache_path(path, tag)
        tmp = cache.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, cache)
        logger.info("DjVu OCR: результат закеширован → %s (%s стр.)", cache.name, len(pages))
    except OSError as exc:
        logger.warning("DjVu OCR: не удалось сохранить кеш '%s': %s", path.name, exc)


def _ocr_one_page(
    real_path: Path,
    page: int,
    tmp: Path,
    tessdata_args: list[str],
) -> tuple[int, str | None]:
    """ddjvu → PNM → optional ImageMagick → tesseract."""
    pnm = tmp / f"page_{page:05d}.pnm"
    proc = tmp / f"page_{page:05d}_p.pnm"
    cleanup = [pnm]
    try:
        scale = int(getattr(config, "OCR_DJVU_SCALE", 300))
        r = subprocess.run(
            [
                "ddjvu",
                "-format=pnm",
                f"-scale={scale}",
                f"-page={page}",
                str(real_path),
                str(pnm),
            ],
            capture_output=True,
            timeout=120,
        )
        if r.returncode != 0 or not pnm.exists():
            logger.warning("DjVu OCR: ddjvu не смог отрендерить стр. %s", page)
            return page, None

        ocr_input = pnm
        if getattr(config, "OCR_PREPROCESS", False):
            args = list(getattr(config, "OCR_PREPROCESS_ARGS", [
                "-deskew", "40%", "-colorspace", "Gray", "-threshold", "55%",
            ]))
            rc = subprocess.run(
                ["convert", str(pnm), *args, str(proc)],
                capture_output=True,
                timeout=90,
            )
            if rc.returncode == 0 and proc.exists():
                ocr_input = proc
                cleanup.append(proc)

        lang = getattr(config, "FIGURE_OCR_LANG", "rus+eng")
        txt_base = tmp / f"page_{page:05d}"
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
        r2 = subprocess.run(
            ["tesseract", str(ocr_input), str(txt_base), "-l", lang, *tessdata_args, "txt"],
            capture_output=True,
            timeout=180,
            env=env,
        )
        txt_file = txt_base.with_suffix(".txt")
        if r2.returncode == 0 and txt_file.exists():
            text = _clean_text(txt_file.read_text(encoding="utf-8", errors="replace"))
            return page, (text or None)
        logger.warning("DjVu OCR: tesseract не распознал стр. %s", page)
        return page, None
    except subprocess.TimeoutExpired:
        logger.warning("DjVu OCR: timeout на странице %s", page)
        return page, None
    except Exception as exc:
        logger.warning("DjVu OCR: ошибка стр. %s: %s", page, exc)
        return page, None
    finally:
        for f in cleanup:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass


def ocr_pages(path: Path) -> PageList:
    """Parallel page OCR for DjVu without a text layer."""
    cached = load_ocr_cache(path)
    if cached is not None:
        return cached

    try:
        subprocess.run(["tesseract", "--version"], capture_output=True, timeout=5)
    except FileNotFoundError:
        logger.error(
            "DjVu OCR: tesseract не установлен. "
            "sudo apt install tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng"
        )
        return []

    total = page_count(path)
    if total == 0:
        logger.error("DjVu OCR: не удалось определить число страниц '%s'", path.name)
        return []

    tessdata_args = _tessdata_args()
    workers = max(1, min(int(getattr(config, "OCR_WORKERS", 2)), total))
    logger.warning(
        "DjVu '%s' без текстового слоя — OCR %s стр. (tesseract, %s воркеров%s)...",
        path.name,
        total,
        workers,
        ", tessdata_best" if tessdata_args else "",
    )
    real_path = path.resolve()
    results: dict[int, str] = {}
    with tempfile.TemporaryDirectory(prefix="djvu_ocr_") as tmpdir:
        tmp = Path(tmpdir)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {
                ex.submit(_ocr_one_page, real_path, p, tmp, tessdata_args): p
                for p in range(1, total + 1)
            }
            for fut in as_completed(futs):
                page, text = fut.result()
                if text:
                    results[page] = text

    pages = [{"page_num": p, "text": results[p]} for p in sorted(results)]
    logger.info("DjVu OCR: распознано %s/%s страниц из '%s'", len(pages), total, path.name)
    save_ocr_cache(path, pages)
    return pages


def ddjvu_to_pdf(path: Path, out_pdf: Path) -> bool:
    """Rasterize whole DjVu to image-only PDF via ddjvu."""
    scale = int(getattr(config, "OCR_DJVU_SCALE", 300))
    try:
        r = subprocess.run(
            ["ddjvu", "-format=pdf", f"-scale={scale}", str(path), str(out_pdf)],
            capture_output=True,
            timeout=600,
        )
        return r.returncode == 0 and out_pdf.exists()
    except subprocess.TimeoutExpired:
        logger.error("DjVu→PDF: timeout (10 мин) на '%s'", path.name)
        return False
    except FileNotFoundError:
        logger.error("DjVu→PDF: ddjvu не установлен (пакет djvulibre-bin).")
        return False


def ocr_docling(
    path: Path,
    *,
    run_ocr_on_pdf: OcrPdfFn,
    extract_pdf_docling: ExtractPdfFn,
) -> PageList:
    """ddjvu → PDF → ocrmypdf → Docling (table-aware scan path)."""
    cached = load_ocr_cache(path, tag="docling")
    if cached is not None:
        return cached

    total = page_count(path)
    logger.warning(
        "DjVu '%s' без текстового слоя (%s стр.) — OCR+Docling для сохранения таблиц...",
        path.name,
        total,
    )
    work_dir = Path(config.OCR_CACHE_DIR)
    work_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="djvu_docling_", dir=str(work_dir)) as tmpdir:
        tmp = Path(tmpdir)
        raster_pdf = tmp / f"{path.stem}.pdf"
        if not ddjvu_to_pdf(path, raster_pdf):
            logger.error("DjVu→PDF: не удалось растеризовать '%s'.", path.name)
            return []
        ocr_pdf = run_ocr_on_pdf(raster_pdf, max(600, 3 * max(total, 1)))
        if ocr_pdf is None:
            logger.error("DjVu→PDF→OCR: ocrmypdf не смог обработать '%s'.", path.name)
            return []
        pages = extract_pdf_docling(ocr_pdf)

    if pages:
        logger.info("DjVu OCR+Docling: %s/%s стр. из '%s'", len(pages), total, path.name)
        save_ocr_cache(path, pages, tag="docling")
    return pages


def _missing_djvulibre(path: Path) -> PageList:
    logger.error(
        "DjVu '%s': djvulibre-bin не установлен. "
        "Установите: sudo apt install djvulibre-bin "
        "(или scripts/install-djvu-deps.sh)",
        path.name,
    )
    return []


def extract_djvu(path: Path) -> PageList:
    """DjVu → pages: text layer (djvutxt) or page OCR (ddjvu+tesseract)."""
    if not is_djvulibre_available():
        return _missing_djvulibre(path)
    if has_text(path):
        return extract_text_layer(path)
    return ocr_pages(path)


def extract_djvu_docling(
    path: Path,
    *,
    run_ocr_on_pdf: OcrPdfFn,
    extract_pdf_docling: ExtractPdfFn,
) -> PageList:
    """DjVu → pages; scans use OCR+Docling for markdown tables."""
    if not is_djvulibre_available():
        return _missing_djvulibre(path)
    if has_text(path):
        return extract_text_layer(path)
    return ocr_docling(
        path,
        run_ocr_on_pdf=run_ocr_on_pdf,
        extract_pdf_docling=extract_pdf_docling,
    )
