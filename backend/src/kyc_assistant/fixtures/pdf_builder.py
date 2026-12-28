"""Synthetic SPECIMEN PDF generator using PyMuPDF (fitz) + Pillow (zero extra binaries)."""

import io
import re
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageFilter

_FZ_IMG_RE = re.compile(rb"/fzImg[^\s/<>\[\]]+")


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
        raw_rgb = img.tobytes()
        img_pix = fitz.Pixmap(fitz.csRGB, img.width, img.height, raw_rgb, False)
        doc.close()
        img_doc = fitz.open()
        img_page = img_doc.new_page(width=595, height=842)
        img_page.insert_image(fitz.Rect(0, 0, 595, 842), pixmap=img_pix, overlay=True)
        _save_deterministic_pdf(img_doc, output_path, title)
    else:
        _save_deterministic_pdf(doc, output_path, title)
    return output_path


def _normalize_image_resource_names(doc: fitz.Document) -> None:
    """Replace PyMuPDF's process-counter /fzImg-... names with deterministic /fzImg0, /fzImg1, ..."""
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        renames: dict[bytes, bytes] = {}
        for img in page.get_images(full=True):
            name = img[7]
            if name.startswith("fzImg"):
                key = b"/" + name.encode("ascii")
                if key not in renames:
                    renames[key] = f"/fzImg{len(renames)}".encode("ascii")
        if not renames:
            continue

        def _replace(match: re.Match[bytes], mapping: dict[bytes, bytes] = renames) -> bytes:
            token = match.group(0)
            return mapping.get(token, token)

        res_key = doc.xref_get_key(page.xref, "Resources")
        target_xref = int(res_key[1].split()[0]) if res_key[0] == "xref" else page.xref
        obj_text = doc.xref_object(target_xref, compressed=False).encode("latin-1")
        updated_text = _FZ_IMG_RE.sub(_replace, obj_text)
        if updated_text != obj_text:
            doc.update_object(target_xref, updated_text.decode("latin-1"))

        for c_xref in page.get_contents():
            stream = doc.xref_stream(c_xref)
            if stream:
                updated_stream = _FZ_IMG_RE.sub(_replace, stream)
                if updated_stream != stream:
                    doc.update_stream(c_xref, updated_stream)


def _save_deterministic_pdf(doc: fitz.Document, output_path: Path, title: str) -> None:
    """Save a PDF with fixed metadata, image resource names, and trailer /ID."""
    _normalize_image_resource_names(doc)
    doc.set_metadata(
        {
            "title": title,
            "author": "kyc-assistant-synthetic",
            "creationDate": "D:20261001000000Z",
            "modDate": "D:20261001000000Z",
        }
    )
    doc.del_xml_metadata()
    doc.xref_set_key(
        -1,
        "ID",
        "[<00000000000000000000000000000000><00000000000000000000000000000000>]",
    )
    doc.save(str(output_path), garbage=0, deflate=False, no_new_id=True)
    doc.close()
