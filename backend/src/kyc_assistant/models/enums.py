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
