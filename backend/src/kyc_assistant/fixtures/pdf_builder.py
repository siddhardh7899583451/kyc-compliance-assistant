"""Synthetic SPECIMEN PDF generator using PyMuPDF (fitz) + Pillow (zero extra binaries)."""

import io
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageFilter


def render_specimen_pdf(
    output_path: Path,
    title: str,
    lines: list[str],
    *,
    image_only: bool = False,
    blur_and_rotate: bool = False,
) -> Path:
    """Write a deterministic SPECIMEN-marked PDF (text-layer or rasterized image-only)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    y = 48
    page.insert_text((40, y), "SPECIMEN — NOT A REAL DOCUMENT", fontsize=14, color=(0.75, 0.1, 0.1))
    y += 28
    page.insert_text((40, y), title, fontsize=13, fontname="helv")
    y += 24
    for line in lines:
        page.insert_text((40, y), line, fontsize=10, fontname="cour")
        y += 16
        if y > 790:
            page = doc.new_page(width=595, height=842)
            y = 48

    if image_only or blur_and_rotate:
        # Render to image-only PDF (strips text layer so grounding runs in ocr_fuzzy mode)
        pix = page.get_pixmap(dpi=120)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        if blur_and_rotate:
            img = img.filter(ImageFilter.GaussianBlur(radius=2.2)).rotate(4.0, expand=True, fillcolor="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        doc.close()
        img_doc = fitz.open()
        img_page = img_doc.new_page(width=595, height=842)
        img_page.insert_image(fitz.Rect(0, 0, 595, 842), stream=buf.getvalue())
        img_doc.set_metadata({"title": title, "author": "kyc-assistant-synthetic", "creationDate": "D:20261001000000Z", "modDate": "D:20261001000000Z"})
        img_doc.save(str(output_path), garbage=0, deflate=False, no_new_id=True)
        img_doc.close()
    else:
        doc.set_metadata({"title": title, "author": "kyc-assistant-synthetic", "creationDate": "D:20261001000000Z", "modDate": "D:20261001000000Z"})
        doc.save(str(output_path), garbage=0, deflate=False, no_new_id=True)
        doc.close()
    return output_path
