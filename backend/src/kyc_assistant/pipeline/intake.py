"""PDF intake, safe structural checks, hash-based duplicate detection, and deterministic routing."""

import hashlib
import os
import re
from pathlib import Path

import pymupdf as fitz
from kyc_assistant.config.thresholds import DEFAULT_THRESHOLDS, PolicyThresholds
from kyc_assistant.models.case import DocumentMeta
from kyc_assistant.models.enums import DocType
from kyc_assistant.pipeline.ocr import ocr_pdf_bytes

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_PAGES = DEFAULT_THRESHOLDS.max_document_pages
_SUSPICIOUS_RE = re.compile(rb"/(JavaScript|JS|OpenAction|Launch|EmbeddedFile)(?![A-Za-z0-9])")
_SUSPICIOUS_KEYWORDS = ("JavaScript", "JS", "OpenAction", "Launch", "EmbeddedFile")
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


def _configured_max_pages() -> int | None:
    """Read an optional page cap from ``KYC_MAX_DOCUMENT_PAGES`` or ``MAX_DOCUMENT_PAGES``."""
    raw = (
        os.getenv("KYC_MAX_DOCUMENT_PAGES", "").strip()
        or os.getenv("MAX_DOCUMENT_PAGES", "").strip()
    )
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def detect_suspicious_pdf_constructs(raw: bytes) -> tuple[str, ...]:
    """Dependency-free scan for active/embedded PDF name objects (conservative byte scan)."""
    found = {match.group(1).decode("ascii") for match in _SUSPICIOUS_RE.finditer(raw)}
    return tuple(keyword for keyword in _SUSPICIOUS_KEYWORDS if keyword in found)


def inspect_pdf(
    path: Path | str,
    *,
    declared_type: DocType | None = None,
    enable_ocr: bool | None = None,
    max_pages: int | None = None,
    max_bytes: int | None = None,
    thresholds: PolicyThresholds | None = None,
) -> tuple[DocumentMeta, str]:
    file_path = Path(path)
    active_thresholds = thresholds or DEFAULT_THRESHOLDS
    size = file_path.stat().st_size
    byte_limit = max_bytes if max_bytes is not None else active_thresholds.max_doc_bytes
    if size == 0:
        raise ValueError("PDF file is empty")
    if size > byte_limit:
        raise ValueError(f"PDF exceeds {byte_limit} byte intake limit")
    raw = file_path.read_bytes()
    if not raw.startswith(b"%PDF-"):
        raise ValueError("File content is not a PDF")

    page_limit = max_pages
    if page_limit is None:
        page_limit = _configured_max_pages() or active_thresholds.max_document_pages
    if page_limit < 1:
        raise ValueError("max_pages must be at least 1")
    suspicious = detect_suspicious_pdf_constructs(raw)
    digest = hashlib.sha256(raw).hexdigest()
    with fitz.open(stream=raw, filetype="pdf") as document:
        page_count = len(document)
        if page_count == 0:
            raise ValueError("PDF contains no pages")
        if page_count > page_limit:
            raise ValueError(f"PDF exceeds maximum page count of {page_limit} pages (found {page_count})")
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
    warnings = tuple(f"Suspicious PDF construct detected: /{keyword}" for keyword in suspicious)
    if ocr_applied and ocr_confidence is not None and ocr_confidence < active_thresholds.ocr_min_confidence:
        warnings = (
            *warnings,
            f"Low OCR confidence: {ocr_confidence:.1f} < {active_thresholds.ocr_min_confidence:.1f}",
        )
    meta = DocumentMeta(
        doc_id=digest[:16], filename=file_path.name, declared_type=declared_type,
        routed_type=routed_type, router_method=method, sha256=digest,
        has_text_layer=has_text, text_source=text_source,
        ocr_applied=ocr_applied, ocr_engine=ocr_engine, ocr_confidence=ocr_confidence,
        page_count=page_count, intake_warnings=warnings, suspicious_keywords=suspicious,
    )
    return meta, text
