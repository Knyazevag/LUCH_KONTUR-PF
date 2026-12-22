"""Extraction settings for the portable install. Paths follow KONTUR_ROOT."""

from __future__ import annotations

import os
from pathlib import Path

from paths import OCR_CACHE, ROOT

OCR_CACHE_DIR = OCR_CACHE
KONTUR_HOME = ROOT

DOCLING_MAX_PAGES = int(os.getenv("KONTUR_DOCLING_MAX_PAGES", "150"))
DOCLING_WINDOW_PAGES = int(os.getenv("KONTUR_DOCLING_WINDOW_PAGES", "100"))
DOCLING_CONVERTER_RECYCLE_EVERY = int(os.getenv("KONTUR_DOCLING_RECYCLE_EVERY", "30"))
DOCLING_PICTURE_DESCRIPTION = False
USE_DOCLING = os.getenv("KONTUR_USE_DOCLING", "1").lower() in ("1", "true", "yes")

FIGURE_OCR_ENABLED = os.getenv("KONTUR_FIGURE_OCR", "1").lower() in ("1", "true", "yes")
FIGURE_OCR_MAX = int(os.getenv("KONTUR_FIGURE_OCR_MAX", "40"))
FIGURE_OCR_MIN_SIDE = int(os.getenv("KONTUR_FIGURE_OCR_MIN_SIDE", "80"))
FIGURE_OCR_LANG = os.getenv("KONTUR_FIGURE_OCR_LANG", "rus+eng")

TABLE_ROWS_INLINE = os.getenv("KONTUR_TABLE_ROWS_INLINE", "0").lower() in ("1", "true", "yes")
TABLE_ROWS_INLINE_MAX = int(os.getenv("KONTUR_TABLE_ROWS_INLINE_MAX", "40"))

OCR_PDF_SKIP_BIG = 50
OCR_PDF_JOBS = 1
OCR_PDF_DESKEW = True
OCR_PDF_ROTATE = True
OCR_PDF_CLEAN = False

OCR_DJVU_SCALE = int(os.getenv("KONTUR_OCR_DJVU_SCALE", "300"))
OCR_WORKERS = max(1, int(os.getenv("KONTUR_OCR_WORKERS", str(max(1, (os.cpu_count() or 4) - 2)))))
OCR_PREPROCESS = os.getenv("KONTUR_OCR_PREPROCESS", "0").lower() in ("1", "true", "yes")
OCR_PREPROCESS_ARGS: list[str] = ["-deskew", "40%", "-colorspace", "Gray", "-threshold", "55%"]
OCR_USE_BEST = os.getenv("KONTUR_OCR_USE_BEST", "0").lower() in ("1", "true", "yes")
TESSDATA_BEST_DIR = Path(os.getenv("KONTUR_TESSDATA_BEST_DIR", str(ROOT / "tessdata_best")))
