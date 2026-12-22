"""Install-root paths. Override with KONTUR_ROOT; default is the parent of app/."""

from __future__ import annotations

import os
from pathlib import Path


def kontur_root() -> Path:
    env = (os.environ.get("KONTUR_ROOT") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


ROOT = kontur_root()
ARCHIVE = ROOT / "archive"
EXPORTS = ROOT / "exports"
INDEX = ROOT / "index"
LOGS = ROOT / "logs"
OCR_CACHE = INDEX / "ocr_cache"
DB_PATH = INDEX / "assistant.sqlite"
HISTORY_PATH = INDEX / "project-history.json"
LIMIT_LOG = LOGS / "assistant-limits.log"
