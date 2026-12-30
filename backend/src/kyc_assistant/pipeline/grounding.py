"""Quote grounding plus deterministic confidence and uncertainty flags."""

from kyc_assistant.config.thresholds import DEFAULT_THRESHOLDS, PolicyThresholds
from kyc_assistant.models.enums import GroundingMode, UncertaintyFlag
from kyc_assistant.models.extraction import ExtractedField, GroundedField
from kyc_assistant.pipeline.crypto_checks import normalize_text_for_grounding

_REASONS: dict[UncertaintyFlag, str] = {
    UncertaintyFlag.OCR_FUZZY_GROUNDING: "Quote was grounded against an OCR transcript rather than a text layer",
    UncertaintyFlag.LOW_OCR_CONFIDENCE: "Document OCR confidence is below the configured review threshold",
    UncertaintyFlag.OCR_CONFIDENCE_UNAVAILABLE: "Document OCR confidence was unavailable",
    UncertaintyFlag.LOW_FIELD_CONFIDENCE: "Deterministic field confidence is below the review threshold",
    UncertaintyFlag.QUOTE_NOT_FOUND: "Field quote was not found in the document text",
    UncertaintyFlag.VALUE_NOT_IN_QUOTE: "Extracted value is not contained in the matched quote",
    UncertaintyFlag.MISSING_VALUE: "Extracted value or quote is missing",
}


def _unwrap_quotes(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    return text


def _finish_flags(flags: list[UncertaintyFlag]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    ordered = [flag for flag in UncertaintyFlag if flag in flags]
    return tuple(flag.value for flag in ordered), tuple(_REASONS[flag] for flag in ordered)


def ground_field(
    name: str,
    field: ExtractedField,
    document_text: str,
    *,
    has_text_layer: bool,
    ocr_confidence: float | None = None,
    thresholds: PolicyThresholds = DEFAULT_THRESHOLDS,
) -> GroundedField:
    """Ground a field quote against PDF text and derive deterministic confidence.

    Text layers use exact normalized matching (``exact_text_layer``). Image-only
    documents use the OCR transcript with fuzzy matching and always report
    ``ocr_fuzzy``; callers must still keep image-only documents out of auto-clear.
    Confidence is computed here, never accepted from the reader/model.
    """
    mode = GroundingMode.EXACT_TEXT_LAYER if has_text_layer else GroundingMode.OCR_FUZZY
    if field.value is None or field.quote is None:
        missing_flags = [UncertaintyFlag.MISSING_VALUE]
        if not has_text_layer:
            missing_flags.append(UncertaintyFlag.OCR_FUZZY_GROUNDING)
        flag_values, reasons = _finish_flags(missing_flags)
        return GroundedField(
            field_name=name, value=field.value, quote=field.quote, quote_found=False,
            value_matches_quote=False, grounding_mode=mode, confidence=0.0,
            uncertainty_flags=flag_values, uncertainty_reasons=reasons,
        )
    if not has_text_layer and not document_text.strip():
        empty_flags = [UncertaintyFlag.OCR_FUZZY_GROUNDING, UncertaintyFlag.QUOTE_NOT_FOUND]
        if ocr_confidence is None:
            empty_flags.append(UncertaintyFlag.OCR_CONFIDENCE_UNAVAILABLE)
        elif ocr_confidence < thresholds.ocr_min_confidence:
            empty_flags.append(UncertaintyFlag.LOW_OCR_CONFIDENCE)
        empty_flags.append(UncertaintyFlag.LOW_FIELD_CONFIDENCE)
        flag_values, reasons = _finish_flags(empty_flags)
        return GroundedField(
            field_name=name, value=field.value, quote=field.quote, quote_found=False,
            value_matches_quote=False, grounding_mode=mode, confidence=0.0,
            uncertainty_flags=flag_values, uncertainty_reasons=reasons,
        )
    normalized_text = normalize_text_for_grounding(document_text)
    normalized_quote = normalize_text_for_grounding(field.quote)
    candidates = [normalized_quote]
    unwrapped = _unwrap_quotes(normalized_quote)
    if unwrapped != normalized_quote:
        candidates.append(unwrapped)
    matched_quote = next((candidate for candidate in candidates if candidate and candidate in normalized_text), "")
    quote_found = bool(matched_quote)
    normalized_value = normalize_text_for_grounding(field.value or "")
    value_matches = bool(normalized_value) and f" {normalized_value} " in f" {matched_quote} "

    flags: list[UncertaintyFlag] = []
    if not quote_found:
        flags.append(UncertaintyFlag.QUOTE_NOT_FOUND)
    elif not value_matches:
        flags.append(UncertaintyFlag.VALUE_NOT_IN_QUOTE)

    if has_text_layer:
        confidence = 1.0 if quote_found and value_matches else (0.35 if quote_found else 0.0)
    else:
        flags.append(UncertaintyFlag.OCR_FUZZY_GROUNDING)
        if ocr_confidence is None:
            flags.append(UncertaintyFlag.OCR_CONFIDENCE_UNAVAILABLE)
            base_confidence = 0.60 if quote_found and value_matches else (0.30 if quote_found else 0.10)
        else:
            if ocr_confidence < thresholds.ocr_min_confidence:
                flags.append(UncertaintyFlag.LOW_OCR_CONFIDENCE)
            if quote_found and value_matches:
                bounded = max(0.0, min(100.0, ocr_confidence))
                base_confidence = 0.30 + 0.65 * (bounded / 100.0)
            else:
                base_confidence = 0.30 if quote_found else 0.10
        confidence = min(0.95, base_confidence)
        if UncertaintyFlag.LOW_OCR_CONFIDENCE in flags:
            confidence = min(confidence, max(0.0, thresholds.field_confidence_threshold - 0.01))
    if confidence < thresholds.field_confidence_threshold:
        flags.append(UncertaintyFlag.LOW_FIELD_CONFIDENCE)
    confidence = round(confidence, 4)
    flag_values, reasons = _finish_flags(flags)
    return GroundedField(
        field_name=name, value=field.value, quote=field.quote, quote_found=quote_found,
        value_matches_quote=value_matches, grounding_mode=mode, confidence=confidence,
        uncertainty_flags=flag_values, uncertainty_reasons=reasons,
    )


def locate_quote_span(quote: str | None, document_text: str, *, context_chars: int = 48) -> dict[str, object] | None:
    """Locate a normalized quote region in raw document text for evidence highlighting.

    Returns character offsets, 1-based line number, and surrounding context snippet,
    or ``None`` when the quote cannot be found.
    """
    if not quote or not document_text:
        return None
    raw_candidates = [quote.strip()]
    unwrapped = _unwrap_quotes(raw_candidates[0])
    if unwrapped != raw_candidates[0]:
        raw_candidates.append(unwrapped.strip())

    lower_doc = document_text.lower()
    for candidate in raw_candidates:
        if not candidate:
            continue
        idx = lower_doc.find(candidate.lower())
        if idx >= 0:
            end = idx + len(candidate)
            before_start = max(0, idx - context_chars)
            after_end = min(len(document_text), end + context_chars)
            return {
                "start_char": idx,
                "end_char": end,
                "line_number": document_text.count("\n", 0, idx) + 1,
                "snippet_before": document_text[before_start:idx],
                "snippet_match": document_text[idx:end],
                "snippet_after": document_text[end:after_end],
                "match_mode": "exact",
            }

    # Whitespace/punctuation-normalized fallback across collapsed tokens
    norm_quote = normalize_text_for_grounding(unwrapped or raw_candidates[0])
    if not norm_quote:
        return None
    norm_doc = normalize_text_for_grounding(document_text)
    nidx = norm_doc.find(norm_quote)
    if nidx < 0:
        return None
    nend = nidx + len(norm_quote)
    before_start = max(0, nidx - context_chars)
    after_end = min(len(norm_doc), nend + context_chars)
    return {
        "start_char": nidx,
        "end_char": nend,
        "line_number": None,
        "snippet_before": norm_doc[before_start:nidx],
        "snippet_match": norm_doc[nidx:nend],
        "snippet_after": norm_doc[nend:after_end],
        "match_mode": "normalized",
    }
