"""Quote grounding and safe text-layer extraction helpers."""

from kyc_assistant.models.enums import GroundingMode
from kyc_assistant.models.extraction import ExtractedField, GroundedField
from kyc_assistant.pipeline.crypto_checks import normalize_text_for_grounding


def _unwrap_quotes(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    return text


def ground_field(name: str, field: ExtractedField, document_text: str, *, has_text_layer: bool) -> GroundedField:
    """Ground a field quote against PDF text.

    Text layers use exact normalized matching (``exact_text_layer``). Image-only
    documents use the OCR transcript with fuzzy matching and always report
    ``ocr_fuzzy``; callers must still keep image-only documents out of auto-clear.
    """
    mode = GroundingMode.EXACT_TEXT_LAYER if has_text_layer else GroundingMode.OCR_FUZZY
    if field.value is None or field.quote is None:
        return GroundedField(
            field_name=name, value=field.value, quote=field.quote, quote_found=False,
            value_matches_quote=False, grounding_mode=mode,
        )
    if not has_text_layer and not document_text.strip():
        return GroundedField(
            field_name=name, value=field.value, quote=field.quote, quote_found=False,
            value_matches_quote=False, grounding_mode=mode,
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
    return GroundedField(
        field_name=name, value=field.value, quote=field.quote, quote_found=quote_found,
        value_matches_quote=value_matches, grounding_mode=mode,
    )
