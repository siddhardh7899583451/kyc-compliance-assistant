"""Core KYC enumerations."""

from enum import StrEnum


class ApplicantType(StrEnum):
    INDIVIDUAL = "individual"
    CORPORATE = "corporate"


class DocType(StrEnum):
    APPLICATION = "application"
    PASSPORT = "passport"
    PROOF_OF_ADDRESS = "proof_of_address"
    BANK_STATEMENT = "bank_statement"
    REGISTRY_EXTRACT = "registry_extract"
    SHAREHOLDER_REGISTER = "shareholder_register"
    UNKNOWN = "unknown"


class CheckStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


class GroundingMode(StrEnum):
    EXACT_TEXT_LAYER = "exact_text_layer"
    OCR_FUZZY = "ocr_fuzzy"
    UNAVAILABLE = "unavailable"


class UncertaintyFlag(StrEnum):
    """Deterministic field-level uncertainty flags (never model-emitted)."""

    OCR_FUZZY_GROUNDING = "ocr_fuzzy_grounding"
    LOW_OCR_CONFIDENCE = "low_ocr_confidence"
    OCR_CONFIDENCE_UNAVAILABLE = "ocr_confidence_unavailable"
    LOW_FIELD_CONFIDENCE = "low_field_confidence"
    QUOTE_NOT_FOUND = "quote_not_found"
    VALUE_NOT_IN_QUOTE = "value_not_in_quote"
    MISSING_VALUE = "missing_value"


class CaseRoute(StrEnum):
    AUTO_CLEARED = "AUTO_CLEARED"
    REVIEW_QUEUE = "REVIEW_QUEUE"
    REJECTED_PENDING_CONFIRMATION = "REJECTED_PENDING_CONFIRMATION"


class CaseStatus(StrEnum):
    RECEIVED = "RECEIVED"
    EXTRACTING = "EXTRACTING"
    VERIFYING = "VERIFYING"
    AUTO_CLEARED = "AUTO_CLEARED"
    REVIEW_QUEUE = "REVIEW_QUEUE"
    REJECTED_PENDING_CONFIRMATION = "REJECTED_PENDING_CONFIRMATION"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    INFO_REQUESTED = "INFO_REQUESTED"


class RiskTier(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class DecisionOutcome(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_INFO = "request_info"
