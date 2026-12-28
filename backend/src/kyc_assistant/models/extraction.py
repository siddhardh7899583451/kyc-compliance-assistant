"""Strict LLM reader schema: {value, quote} ONLY (no verified/risk/confidence fields)."""

from pydantic import BaseModel, ConfigDict

from kyc_assistant.models.enums import DocType, GroundingMode


class ExtractedField(BaseModel):
    """Single extracted document field bound to a verbatim quote.

    Deliberately excludes verified, approved, risk_level, or confidence fields.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: str | None = None
    quote: str | None = None


class GroundedField(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    field_name: str
    value: str | None
    quote: str | None
    quote_found: bool
    value_matches_quote: bool
    grounding_mode: GroundingMode


class DocumentExtraction(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    doc_id: str
    doc_type: DocType
    fields: dict[str, ExtractedField]
    attempts: int = 1
    model_id: str = ""
    prompt_version: str = ""
    extraction_unknown: bool = False
    error: str | None = None
