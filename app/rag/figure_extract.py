"""figure_extract — offline figure/chart text for KONTUR RAG ingest.

Caption geometry and decor filters adapted from kms_akn
`TECHWRITER/doc_figures.py`. Picture *description* in kms_akn ingest uses
Docling+SmolVLM (`DOCLING_PICTURE_DESCRIPTION`); that path stays off in
KONTUR. Instead, cropped images go through system `tesseract` (same stack as
ocrmypdf) so axis titles / painted labels can land in chunks as
`[Рисунок] …` — same marker family as kms_akn picture-desc append.

Never raises to the caller: missing deps or bad files → empty list.
"""
from __future__ import annotations

import hashlib
import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("figure_extract")

MIN_BYTES = 6_000
MIN_SIDE = 80  # KONTUR default softer than doc_figures PPT (180); config overrides
MIN_AREA = 8_000
ASPECT_LIMITS = (0.1, 10.0)
REPEAT_AS_DECOR = 3
PAGE_COVER_MAX = 0.85

_CAPTION_RE = re.compile(
    r"^\s*(рис(?:унок|\.)?|figure|fig\.?|табл)\s*\.?\s*\d+", re.I
)
_CAPTION_MAX = 220
_AXIS_HINT_RE = re.compile(
    r"(ось|axis|x\s*[=:]|y\s*[=:]|масштаб|legend|легенд|"
    r"температур|давлен|глубин|проницаем|порист|вязкост|"
    r"temperature|pressure|depth|permeability|porosity|viscosity)",
    re.I,
)


@dataclass
class FigureHit:
    page: int
    caption: str
    ocr_text: str
    width: int
    height: int
    sha: str

    def as_chunk_text(self) -> str:
        parts = []
        if self.caption:
            parts.append(self.caption)
        if self.ocr_text:
            parts.append(self.ocr_text)
        body = "\n".join(parts).strip()
        return f"[Рисунок] {body}" if body else ""


def _norm_caption(text: str) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text[:_CAPTION_MAX]


def _ext_of(blob: bytes) -> str:
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if blob[:3] == b"\xff\xd8\xff":
        return "jpg"
    if blob[:4] == b"GIF8":
        return "gif"
    if blob[:2] == b"BM":
        return "bmp"
    if blob[:4] == b"II*\x00" or blob[:4] == b"MM\x00*":
        return "tif"
    return "png"


def _acceptable(
    blob: bytes,
    size: tuple[int, int] | None,
    *,
    min_side: int,
    min_bytes: int = MIN_BYTES,
    min_area: int = MIN_AREA,
) -> bool:
    if len(blob) < min_bytes or not size:
        return False
    w, h = size
    if min(w, h) < min_side or w * h < min_area:
        return False
    ratio = w / h if h else 0
    return ASPECT_LIMITS[0] <= ratio <= ASPECT_LIMITS[1]


def _tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def ocr_image_bytes(blob: bytes, *, lang: str, ext: str = "png") -> str:
    """Run system tesseract on an image blob; empty string on failure."""
    if not blob or not _tesseract_available():
        return ""
    with tempfile.TemporaryDirectory(prefix="fig_ocr_") as td:
        img_path = Path(td) / f"img.{ext or 'png'}"
        img_path.write_bytes(blob)
        out_base = Path(td) / "out"
        try:
            result = subprocess.run(
                [
                    "tesseract",
                    str(img_path),
                    str(out_base),
                    "-l",
                    lang,
                    "--psm",
                    "6",
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("tesseract failed: %s", exc)
            return ""
        txt_path = Path(str(out_base) + ".txt")
        if result.returncode != 0 or not txt_path.exists():
            return ""
        text = txt_path.read_text(encoding="utf-8", errors="replace")
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return text[:2000]


def _pdf_caption(blocks: list, rect) -> str:
    """Nearest text under the image; prefer «Рисунок N» / «Figure N»."""
    if rect is None:
        return ""
    below = []
    for b in blocks:
        x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], (b[4] or "").strip()
        if not text or y0 < rect.y1 - 6 or y0 - rect.y1 > 120:
            continue
        if x1 < rect.x0 - 20 or x0 > rect.x1 + 20:
            continue
        below.append((y0 - rect.y1, text))
    below.sort(key=lambda t: t[0])
    numbered = [t for _, t in below if _CAPTION_RE.match(t)]
    if numbered:
        return numbered[0]
    return below[0][1] if below else ""


def extract_pdf_figures(
    path: Path,
    *,
    max_figures: int = 40,
    min_side: int = MIN_SIDE,
    lang: str = "rus+eng",
    do_ocr: bool = True,
) -> list[FigureHit]:
    """PDF embedded images → caption + optional tesseract OCR."""
    try:
        import fitz  # noqa: PLC0415
    except ImportError:
        logger.warning("figure_extract: PyMuPDF (fitz) недоступен")
        return []

    raw: list[dict] = []
    try:
        with fitz.open(str(path)) as doc:
            for pno in range(doc.page_count):
                page = doc[pno]
                page_area = abs(page.rect.get_area()) or 1.0
                blocks = [
                    b
                    for b in page.get_text("blocks")
                    if (b[6] if len(b) > 6 else 0) == 0
                ]
                for xref, *_ in page.get_images(full=True):
                    try:
                        info = doc.extract_image(xref)
                    except Exception:
                        continue
                    blob = info.get("image") or b""
                    size = (int(info.get("width") or 0), int(info.get("height") or 0))
                    if not _acceptable(blob, size, min_side=min_side):
                        continue
                    rects = page.get_image_rects(xref)
                    rect = rects[0] if rects else None
                    if rect is not None and abs(rect.get_area()) / page_area > PAGE_COVER_MAX:
                        continue
                    raw.append(
                        {
                            "blob": blob,
                            "size": size,
                            "page": pno + 1,
                            "caption": _norm_caption(_pdf_caption(blocks, rect)),
                            "sha": hashlib.sha1(blob).hexdigest(),
                            "ext": info.get("ext") or _ext_of(blob),
                        }
                    )
                if len(raw) >= max_figures * 2:
                    break
    except Exception as exc:
        logger.warning("figure_extract PDF '%s': %s", path.name, exc)
        return []

    return _finalize_hits(raw, max_figures=max_figures, lang=lang, do_ocr=do_ocr)


def extract_docx_figures(
    path: Path,
    *,
    max_figures: int = 40,
    min_side: int = MIN_SIDE,
    lang: str = "rus+eng",
    do_ocr: bool = True,
) -> list[FigureHit]:
    """DOCX images (paragraph + table flow) with nearby captions — from doc_figures."""
    try:
        from docx import Document  # noqa: PLC0415
        from docx.oxml.ns import qn  # noqa: PLC0415
        from docx.table import Table  # noqa: PLC0415
        from docx.text.paragraph import Paragraph  # noqa: PLC0415
    except ImportError:
        return []

    try:
        doc = Document(str(path))
    except Exception as exc:
        logger.warning("figure_extract DOCX '%s': %s", path.name, exc)
        return []

    def _pars_in_order(container):
        body = container.element.body if hasattr(container, "element") else container._tc
        for child in body.iterchildren():
            if child.tag == qn("w:p"):
                yield Paragraph(child, container)
            elif child.tag == qn("w:tbl"):
                tbl = Table(child, container)
                for row in tbl.rows:
                    for cell in row.cells:
                        for par in cell.paragraphs:
                            yield par

    flow: list[tuple[str, object]] = []
    for par in _pars_in_order(doc):
        rids = [b.get(qn("r:embed")) for b in par._p.findall(".//" + qn("a:blip"))]
        rids = [r for r in rids if r]
        if rids:
            flow.append(("img", rids))
        elif par.text.strip():
            flow.append(("txt", par.text.strip()))

    raw: list[dict] = []
    for i, (kind, payload) in enumerate(flow):
        if kind != "img":
            continue
        below = next((t for k, t in flow[i + 1 : i + 4] if k == "txt"), "")
        above = next((t for k, t in reversed(flow[max(0, i - 3) : i]) if k == "txt"), "")
        if _CAPTION_RE.match(below or ""):
            caption = below
        elif _CAPTION_RE.match(above or ""):
            caption = above
        else:
            caption = below or above
        for rid in payload:
            try:
                blob = doc.part.related_parts[rid].blob
            except KeyError:
                continue
            size = _probe_size(blob)
            if not _acceptable(blob, size, min_side=min_side):
                continue
            raw.append(
                {
                    "blob": blob,
                    "size": size,
                    "page": 1,
                    "caption": _norm_caption(caption),
                    "sha": hashlib.sha1(blob).hexdigest(),
                    "ext": _ext_of(blob),
                }
            )
    return _finalize_hits(raw, max_figures=max_figures, lang=lang, do_ocr=do_ocr)


def extract_pptx_figures(
    path: Path,
    *,
    max_figures: int = 40,
    min_side: int = MIN_SIDE,
    lang: str = "rus+eng",
    do_ocr: bool = True,
) -> list[FigureHit]:
    try:
        from pptx import Presentation  # noqa: PLC0415
    except ImportError:
        return []
    try:
        prs = Presentation(str(path))
    except Exception as exc:
        logger.warning("figure_extract PPTX '%s': %s", path.name, exc)
        return []

    raw: list[dict] = []
    for pno, slide in enumerate(prs.slides, 1):
        texts = [
            sh.text_frame.text.strip()
            for sh in slide.shapes
            if sh.has_text_frame and sh.text_frame.text.strip()
        ]
        caption = next((t for t in texts if _CAPTION_RE.match(t)), texts[0] if texts else "")
        for sh in slide.shapes:
            img = getattr(sh, "image", None)
            if img is None:
                continue
            blob = img.blob
            size = _probe_size(blob)
            if not _acceptable(blob, size, min_side=min_side):
                continue
            raw.append(
                {
                    "blob": blob,
                    "size": size,
                    "page": pno,
                    "caption": _norm_caption(caption),
                    "sha": hashlib.sha1(blob).hexdigest(),
                    "ext": _ext_of(blob),
                }
            )
    return _finalize_hits(raw, max_figures=max_figures, lang=lang, do_ocr=do_ocr)


def _probe_size(blob: bytes) -> tuple[int, int] | None:
    try:
        from PIL import Image  # noqa: PLC0415
        import io  # noqa: PLC0415

        with Image.open(io.BytesIO(blob)) as im:
            return im.size
    except Exception:
        return None


def _finalize_hits(
    raw: list[dict],
    *,
    max_figures: int,
    lang: str,
    do_ocr: bool,
) -> list[FigureHit]:
    counts: dict[str, int] = {}
    for r in raw:
        counts[r["sha"]] = counts.get(r["sha"], 0) + 1
    out: list[FigureHit] = []
    seen: set[str] = set()
    for r in raw:
        if counts[r["sha"]] >= REPEAT_AS_DECOR or r["sha"] in seen:
            continue
        seen.add(r["sha"])
        ocr = ""
        if do_ocr:
            ocr = ocr_image_bytes(r["blob"], lang=lang, ext=r.get("ext") or "png")
            # Prefer OCR that looks like chart labels; keep caption either way.
            if ocr and not (_AXIS_HINT_RE.search(ocr) or len(ocr) >= 12):
                # Still keep short OCR — axis glyphs are often short.
                pass
        hit = FigureHit(
            page=int(r.get("page") or 1),
            caption=r.get("caption") or "",
            ocr_text=ocr,
            width=r["size"][0],
            height=r["size"][1],
            sha=r["sha"],
        )
        if hit.as_chunk_text():
            out.append(hit)
        if len(out) >= max_figures:
            break
    return out


def figures_by_page(hits: list[FigureHit]) -> dict[int, list[FigureHit]]:
    by: dict[int, list[FigureHit]] = {}
    for h in hits:
        by.setdefault(h.page, []).append(h)
    return by


def append_figures_to_pages(pages: list[dict], hits: list[FigureHit]) -> list[dict]:
    """Merge figure texts into page dicts (kms_akn picture-desc style).

    Pages without text but with figures become standalone chunks.
    """
    if not hits:
        return pages
    by = figures_by_page(hits)
    out = [dict(p) for p in pages]
    seen_pages = {p["page_num"] for p in out}
    for p in out:
        extras = by.pop(p["page_num"], None)
        if not extras:
            continue
        block = "\n".join(h.as_chunk_text() for h in extras if h.as_chunk_text())
        if block:
            p["text"] = (p.get("text") or "").rstrip() + "\n\n" + block
            p["_has_figure"] = True
    for pno, extras in by.items():
        block = "\n".join(h.as_chunk_text() for h in extras if h.as_chunk_text())
        if block:
            out.append({"page_num": pno, "text": block, "_has_figure": True})
            seen_pages.add(pno)
    out.sort(key=lambda o: o["page_num"])
    return out
