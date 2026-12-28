"""PDF intake, hash-based duplicate detection, and deterministic document routing."""

import hashlib
import os
import re
from pathlib import Path

import pymupdf as fitz
from kyc_assistant.models.case import DocumentMeta
from kyc_assistant.models.enums import DocType
from kyc_assistant.pipeline.ocr import ocr_pdf_bytes

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
_ROUTES = {
    DocType.APPLICATION: ("application form", "applicant address"),
    DocType.PASSPORT: ("passport", "mrz1:", "passport number:"),
    DocType.PROOF_OF_ADDRESS: ("proof of address", "utility bill"),
    DocType.BANK_STATEMENT: ("bank statement", "iban:"),
    DocType.REGISTRY_EXTRACT: ("registry extract", "company status:"),
    DocType.SHAREHOLDER_REGISTER: ("shareholder register", "ownership chain:"),
}


def route_document(filename: str, text: str) -> tuple[DocType, str]:
    haystack = f"{filename} {text}".casefold()
    for doc_type, markers in _ROUTES.items():
        if any(marker in haystack for marker in markers):
            return doc_type, "filename_or_text_rules"
    return DocType.UNKNOWN, "no_rule_match"


def _ocr_enabled_default() -> bool:
    return os.getenv("KYC_OCR_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}


def inspect_pdf(
    path: Path | str,
    *,
    declared_type: DocType | None = None,
    enable_ocr: bool | None = None,
) -> tuple[DocumentMeta, str]:
    file_path = Path(path)
    size = file_path.stat().st_size
    if size > MAX_DOCUMENT_BYTES:
        raise ValueError(f"PDF exceeds {MAX_DOCUMENT_BYTES} byte intake limit")
    raw = file_path.read_bytes()
    if not raw.startswith(b"%PDF-"):
        raise ValueError("File content is not a PDF")
    digest = hashlib.sha256(raw).hexdigest()
    with fitz.open(stream=raw, filetype="pdf") as document:
        text = "\n".join(page.get_text("text") for page in document)
    has_text = bool(re.sub(r"\s+", "", text))
    text_source = "text_layer" if has_text else "none"
    ocr_applied = False
    ocr_engine: str | None = None
    ocr_confidence: float | None = None
    use_ocr = _ocr_enabled_default() if enable_ocr is None else enable_ocr
    if not has_text and use_ocr:
        ocr = ocr_pdf_bytes(raw)
        if ocr.applied:
            ocr_applied = True
            ocr_engine = f"{ocr.engine} {ocr.version}".strip() if ocr.version else ocr.engine
            ocr_confidence = ocr.mean_confidence
            if ocr.text.strip():
                text = ocr.text
                text_source = "ocr"
    routed_type, method = route_document(file_path.name, text)
    meta = DocumentMeta(
        doc_id=digest[:16], filename=file_path.name, declared_type=declared_type,
        routed_type=routed_type, router_method=method, sha256=digest,
        has_text_layer=has_text, text_source=text_source,
        ocr_applied=ocr_applied, ocr_engine=ocr_engine, ocr_confidence=ocr_confidence,
    )
    return meta, text
