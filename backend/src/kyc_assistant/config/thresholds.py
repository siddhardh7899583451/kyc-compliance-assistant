"""Versioned KYC policy thresholds & settings."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class PolicyThresholds(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_version: str = "kyc-rules-1.0.0"
    reference_date: date = date(2026, 10, 1)
    min_age_years: int = 18
    address_max_age_days: int = 90
    registry_max_age_days: int = 365
    ubo_threshold_pct: Decimal = Decimal("25.00")
    max_extraction_attempts: int = 3
    max_docs_per_case: int = 6
    max_doc_bytes: int = 10 * 1024 * 1024
    max_document_pages: int = Field(default=50, ge=1)
    field_confidence_threshold: float = Field(default=0.80, ge=0.0, le=1.0)
    ocr_min_confidence: float = Field(default=75.0, ge=0.0, le=100.0)
    name_match_threshold: float = Field(default=0.85, ge=0.0, le=1.0)


DEFAULT_THRESHOLDS = PolicyThresholds()
