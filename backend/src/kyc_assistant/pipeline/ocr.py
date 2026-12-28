"""Optional Tesseract OCR for image-only PDFs.

OCR text is *assistive only*: it feeds routing/extraction and fuzzy quote
grounding (``ocr_fuzzy``), but it never upgrades a document to a text layer and
never allows an image-only document to auto-clear. ``pytesseract`` and
``numpy`` are imported lazily so the zero-OCR offline path needs no extra deps.
"""

import importlib.util
import math
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

_WINDOWS_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)


@dataclass(frozen=True)
class OCRResult:
    text: str = ""
    applied: bool = False
    engine: str = "tesseract"
    version: str | None = None
    pages: int = 0
    mean_confidence: float | None = None
    duration_ms: float = 0.0
    error: str | None = None


def resolve_tesseract_cmd() -> str | None:
    """Locate the Tesseract binary: explicit override, PATH, then common install dirs."""
    override = os.getenv("KYC_TESSERACT_CMD", "").strip()
    if override:
        return override if Path(override).exists() else None
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    local = os.getenv("LOCALAPPDATA", "")
    candidates = list(_WINDOWS_CANDIDATES)
    if local:
        candidates.append(str(Path(local) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    return None


def ocr_available() -> bool:
    """True when both ``pytesseract`` and a Tesseract binary are resolvable."""
    if importlib.util.find_spec("pytesseract") is None:
        return False
    cmd = resolve_tesseract_cmd()
    if not cmd:
        return False
    return Path(cmd).exists()


def _configure_pytesseract():
    import pytesseract  # type: ignore[import-not-found]

    cmd = resolve_tesseract_cmd()
    if not cmd:
        raise RuntimeError("Tesseract binary not found (set KYC_TESSERACT_CMD or add it to PATH)")
    pytesseract.pytesseract.tesseract_cmd = cmd
    return pytesseract


def _ocr_variant(pytesseract, image, *, psm: int = 6, lang: str = "eng") -> tuple[str, float, int]:
    """Run one Tesseract pass and rebuild lines from word boxes (single OCR invocation)."""
    data = pytesseract.image_to_data(
        image, lang=lang, config=f"--psm {psm}", output_type=pytesseract.Output.DICT
    )
    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []
    n = len(data.get("text", []))
    for i in range(n):
        word = (data["text"][i] or "").strip()
        if not word:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if conf >= 0:
            confidences.append(conf)
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        lines.setdefault(key, []).append(word)
    text = "\n".join(" ".join(words) for _, words in sorted(lines.items()))
    mean_conf = sum(confidences) / len(confidences) if confidences else 0.0
    return text, mean_conf, len(confidences)


def _quality(text: str, mean_conf: float) -> float:
    chars = len(re.sub(r"\s+", "", text))
    return mean_conf * math.log1p(chars)


def _deskew_and_enhance(image, *, max_skew: float = 8.0, step: float = 0.5):
    """Projection-profile deskew plus 2x Lanczos upscale and unsharp mask."""
    import numpy as np  # type: ignore[import-not-found]
    from PIL import Image, ImageFilter

    gray = image.convert("L")
    scale = min(1.0, 1000.0 / max(gray.width, 1))
    small = gray.resize((max(1, int(gray.width * scale)), max(1, int(gray.height * scale))), Image.Resampling.BILINEAR)
    sample = np.asarray(small, dtype=np.float32)
    threshold = float(sample.mean()) * 0.75

    def score(angle: float) -> float:
        rotated = small.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False, fillcolor=255)
        dark = (np.asarray(rotated, dtype=np.float32) < threshold).astype(np.float32)
        return float(dark.sum(axis=1).var())

    angles = np.arange(-max_skew, max_skew + step / 2, step)
    best_angle = float(max(angles, key=score))
    deskewed = (
        gray.rotate(best_angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=255)
        if abs(best_angle) >= step
        else gray
    )
    enlarged = deskewed.resize((deskewed.width * 2, deskewed.height * 2), Image.Resampling.LANCZOS)
    return enlarged.filter(ImageFilter.UnsharpMask(radius=6, percent=220, threshold=2))


def ocr_pdf_bytes(raw: bytes, *, dpi: int = 300, lang: str = "eng", max_pages: int = 10) -> OCRResult:
    """Render PDF pages to images and OCR them with Tesseract.

    Each page runs a fast raw pass; weak pages (blurred/rotated scans) are
    re-run on a deskewed, upscaled, sharpened variant and the better pass wins.
    """
    if not ocr_available():
        return OCRResult(applied=False, error="Tesseract binary or pytesseract is not available")
    t0 = time.perf_counter()
    try:
        import io

        import pymupdf as fitz
        from PIL import Image

        pytesseract = _configure_pytesseract()
        version = str(pytesseract.get_tesseract_version())
        texts: list[str] = []
        all_conf: list[float] = []
        pages = 0
        with fitz.open(stream=raw, filetype="pdf") as document:
            for page in list(document)[:max_pages]:
                pix = page.get_pixmap(dpi=dpi)
                image = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
                text, conf, words = _ocr_variant(pytesseract, image, psm=6, lang=lang)
                best = (text, conf, words)
                raw_chars = len(re.sub(r"\s+", "", text))
                if conf < 72.0 or raw_chars < 40:
                    enhanced_image = _deskew_and_enhance(image)
                    enhanced = _ocr_variant(pytesseract, enhanced_image, psm=6, lang=lang)
                    if _quality(enhanced[0], enhanced[1]) > _quality(best[0], best[1]):
                        best = enhanced
                texts.append(best[0])
                if best[1] > 0:
                    all_conf.append(best[1])
                pages += 1
        combined = "\n".join(t for t in texts if t.strip())
        mean_conf = round(sum(all_conf) / len(all_conf), 1) if all_conf else None
        return OCRResult(
            text=combined,
            applied=True,
            version=version,
            pages=pages,
            mean_confidence=mean_conf,
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )
    except Exception as exc:  # OCR is optional: never fail intake on an OCR error
        return OCRResult(
            applied=False,
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            error=f"{type(exc).__name__}: {exc}",
        )
