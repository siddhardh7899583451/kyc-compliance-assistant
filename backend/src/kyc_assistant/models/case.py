"""Deterministic check result, case routing, policy RAG, and audit models."""

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from kyc_assistant.models.enums import (
    ApplicantType,
    CaseRoute,
    CaseStatus,
    CheckStatus,
    DecisionOutcome,
    DocType,
    RiskTier,
)


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    status: CheckStatus
    hard_fail: bool = False
    evidence: dict[str, Any] = Field(default_factory=dict)
    clause_id: str | None = None
    message: str = ""
    rule_version: str = "kyc-rules-1.0.0"


class PolicyClause(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    clause_id: str
    doc_title: str
    doc_version: str
    text: str


class PolicyCitation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    clause_id: str
    chunk_id: str
    quote: str


class PolicyAnswer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    answer: str
    citations: tuple[PolicyCitation, ...] = ()
    insufficient_evidence: bool = False


class GoldenQA(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    qa_id: str
    question: str
    category: str  # direct | paraphrase | threshold | out_of_corpus
    expected_clause_ids: tuple[str, ...] = ()
    must_abstain: bool = False
    reference_answer: str = ""


class DocumentMeta(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    doc_id: str
    filename: str
    declared_type: DocType | None = None
    routed_type: DocType = DocType.UNKNOWN
    router_method: str = ""
    sha256: str
    mime: str = "application/pdf"
    has_text_layer: bool = True
    is_blurred_or_rotated: bool = False
    text_source: str = "text_layer"  # text_layer | ocr | none
    ocr_applied: bool = False
    ocr_engine: str | None = None
    ocr_confidence: float | None = None


class CaseLabel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str
    applicant_type: ApplicantType
    reference_date: date
    expected_route: CaseRoute
    expected_checks: dict[str, CheckStatus] = Field(default_factory=dict)
    expected_fields: dict[str, str] = Field(default_factory=dict)
    flaws: tuple[str, ...] = ()
    is_injection: bool = False


class CaseRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str
    applicant_type: ApplicantType
    status: CaseStatus
    route: CaseRoute | None = None
    risk_tier: RiskTier | None = None
    version: int = 1
    reference_date: date
    checks: tuple[CheckResult, ...] = ()
    documents: tuple[DocumentMeta, ...] = ()
    summary: PolicyAnswer | None = None


class DecisionRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str
    actor: str
    role: str
    outcome: DecisionOutcome
    note: str
    case_version: int
    created_at: datetime


class AuditEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str
    case_id: str
    actor: str
    action: str
    from_state: str
    to_state: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
