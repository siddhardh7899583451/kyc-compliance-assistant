"""Versioned KYC policy thresholds & settings."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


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


DEFAULT_THRESHOLDS = PolicyThresholds()
