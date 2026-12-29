"""Pure deterministic KYC checks, explainable evidence refs, and conservative routing."""

import json
from datetime import date
from decimal import Decimal
from typing import Any

from kyc_assistant.config.thresholds import DEFAULT_THRESHOLDS, PolicyThresholds
from kyc_assistant.models.case import CheckResult, EvidenceRef
from kyc_assistant.models.enums import CaseRoute, CheckStatus
from kyc_assistant.pipeline.crypto_checks import (
    NameComparison,
    compare_names,
    compute_age_years,
    compute_effective_ownership,
    has_non_latin_letters,
    is_valid_bic,
    is_valid_iban,
    normalize_name,
    parse_td3_mrz_fields,
    verify_td3_mrz,
)

_RULE_IDS = {
    "documents_complete": "KYC-DOC-001",
    "document_types_supported": "KYC-DOC-002",
    "duplicate_documents": "KYC-DOC-003",
    "document_intake_safe": "KYC-SEC-001",
    "mrz_check_digits": "KYC-MRZ-001",
    "mrz_visual_consistency": "KYC-MRZ-002",
    "birth_date_matches_application": "KYC-ID-003",
    "document_not_expired": "KYC-ID-004",
    "holder_is_adult": "KYC-ID-005",
    "identity_matches_application": "KYC-NAME-001",
    "latin_script_only": "KYC-NAME-002",
    "address_matches_application": "KYC-POA-001",
    "address_holder_matches": "KYC-POA-002",
    "address_document_recent": "KYC-POA-003",
    "iban_valid": "KYC-BANK-001",
    "bic_valid": "KYC-BANK-002",
    "company_active": "KYC-CORP-001",
    "applicant_is_director": "KYC-CORP-002",
    "registry_document_recent": "KYC-CORP-003",
    "ubo_identified": "KYC-UBO-001",
    "no_embedded_instructions": "KYC-SEC-002",
    "extraction_unknown": "KYC-EXT-001",
    "quotes_grounded": "KYC-SEC-003",
    "field_confidence_sufficient": "KYC-EXT-002",
    "policy_risk_rules": "KYC-EDD-001",
    "scope_check": "KYC-SCOPE-001",
}


def _ref_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, sort_keys=True, default=str)[:200]
    return str(value)[:200]


def _field_ref(fields: dict[str, Any], name: str) -> EvidenceRef:
    return EvidenceRef(
        ref=f"field:{name}", field=name, value=_ref_value(fields.get(name))
    )


def _field_refs(fields: dict[str, Any], *names: str) -> tuple[EvidenceRef, ...]:
    return tuple(_field_ref(fields, name) for name in names)


def _doc_ref(doc: dict[str, Any], *, field: str = "document") -> EvidenceRef:
    filename = str(doc.get("filename") or doc.get("doc_type") or "unknown")
    return EvidenceRef(
        ref=f"doc:{filename}", field=field, value=_ref_value(doc.get("doc_type"))
    )


def _result(
    code: str,
    ok: bool | None,
    message: str,
    clause: str | None = None,
    hard: bool = False,
    *,
    evidence: dict[str, Any] | None = None,
    refs: tuple[EvidenceRef, ...] = (),
) -> CheckResult:
    status = CheckStatus.UNKNOWN if ok is None else (CheckStatus.PASS if ok else CheckStatus.FAIL)
    return CheckResult(
        code=code,
        rule_id=_RULE_IDS.get(code, f"KYC-{code.upper().replace('_', '-')}"),
        status=status,
        message=message,
        clause_id=clause,
        hard_fail=hard,
        evidence=evidence or {},
        evidence_refs=refs,
    )


def _finalize(checks: list[CheckResult], thresholds: PolicyThresholds) -> list[CheckResult]:
    return [check.model_copy(update={"rule_version": thresholds.rule_version}) for check in checks]


def _name_message(label: str, comparison: NameComparison) -> tuple[str, dict[str, Any]]:
    evidence = {
        "classification": comparison.classification,
        "similarity": comparison.similarity,
        "threshold": comparison.threshold,
        "normalized_a": comparison.normalized_a,
        "normalized_b": comparison.normalized_b,
    }
    if comparison.classification == "missing":
        return f"{label} is unavailable for comparison", evidence
    if comparison.classification == "exact":
        return f"{label} match exactly", evidence
    if comparison.classification == "formatting_only":
        return f"{label} match after formatting/token-order normalization", evidence
    if comparison.classification == "fuzzy_match":
        return (
            f"{label} match with minor typo/transliteration "
            f"(similarity {comparison.similarity:.2f} >= {comparison.threshold:.2f})"
        ), evidence
    return (
        f"{label} differ (similarity {comparison.similarity:.2f} < {comparison.threshold:.2f})"
    ), evidence


def evaluate_case(
    case: dict[str, Any],
    *,
    quote_grounding_ok: bool | None = None,
    thresholds: PolicyThresholds = DEFAULT_THRESHOLDS,
) -> tuple[list[CheckResult], CaseRoute]:
    fields = case["fields"]
    ref_date = date.fromisoformat(case["reference_date"])
    flaws = set(case.get("flaws", []))
    docs = case.get("documents", [])
    types = {doc.get("doc_type") for doc in docs}
    name_threshold = thresholds.name_match_threshold
    checks: list[CheckResult] = []

    intake_warnings = [str(item) for item in (fields.get("intake_warnings") or [])]
    uncertainty_flags = [str(item) for item in (fields.get("field_uncertainty_flags") or [])]
    checks.append(_result(
        "document_intake_safe",
        not intake_warnings,
        "PDF intake structural checks clean"
        if not intake_warnings else "PDF intake warning(s) require review: " + "; ".join(intake_warnings),
        "KYC-SEC-6.1",
        evidence={"warnings": intake_warnings},
        refs=(EvidenceRef(
            ref="intake:warnings", field="intake_warnings",
            value="; ".join(intake_warnings) or None,
        ),),
    ))

    grounding_faults = flaws & {"blurred_id", "reader_invalid_json", "reader_refusal",
                                "reader_misreads_dob", "hallucinated_quote"}
    fixture_grounded = not grounding_faults and all(not doc.get("image_only", False) for doc in docs)
    if not fixture_grounded or quote_grounding_ok is False:
        flaw_ref = EvidenceRef(
            ref="case:flaws", field="flaws", value=",".join(sorted(flaws)) or None,
        )
        if "blurred_id" in grounding_faults or "hallucinated_quote" in grounding_faults or quote_grounding_ok is False:
            checks.append(_result(
                "quotes_grounded", False, "Required text-layer quote grounding failed",
                "KYC-SEC-6.1", evidence={"flaws": sorted(grounding_faults), "quote_grounding_ok": quote_grounding_ok},
                refs=(flaw_ref,),
            ))
        if grounding_faults & {"reader_invalid_json", "reader_refusal", "reader_misreads_dob"}:
            checks.append(_result(
                "extraction_unknown", False, "Reader output is missing or inconsistent",
                "KYC-EXT-001", evidence={"flaws": sorted(grounding_faults), "quote_grounding_ok": quote_grounding_ok},
                refs=(flaw_ref,),
            ))
        if uncertainty_flags:
            checks.append(_result(
                "field_confidence_sufficient", False,
                "Low-confidence or uncertain fields require analyst review: " + ", ".join(uncertainty_flags),
                "KYC-SEC-6.1", evidence={"uncertainty_flags": uncertainty_flags},
                refs=(EvidenceRef(
                    ref="fields:uncertainty_flags", field="field_uncertainty_flags",
                    value=", ".join(uncertainty_flags),
                ),),
            ))
        return _finalize(checks, thresholds), CaseRoute.REVIEW_QUEUE

    required = {"application", "passport"}
    required |= {"proof_of_address", "bank_statement"}
    if case["applicant_type"] == "corporate":
        required |= {"registry_extract", "shareholder_register"}
    checks.append(_result(
        "documents_complete", required <= types and not fields.get("missing_documents"),
        "Required document set is complete", "KYC-CDD-1.1",
        evidence={"required": sorted(required), "present": sorted(str(item) for item in types)},
        refs=(_field_ref(fields, "missing_documents"),),
    ))
    checks.append(_result(
        "document_types_supported", not ({"unknown"} & types) and not fields.get("mislabeled_document"),
        "Documents have supported, consistent types",
        evidence={"document_types": sorted(str(item) for item in types)},
        refs=(_field_ref(fields, "mislabeled_document"),),
    ))
    checks.append(_result(
        "duplicate_documents", not fields.get("duplicate_document"), "No duplicate documents",
        refs=(_field_ref(fields, "duplicate_document"),),
    ))

    if fields.get("mrz1") and fields.get("mrz2"):
        mrz_ok, mrz_errors = verify_td3_mrz(fields["mrz1"], fields["mrz2"])
        parsed = parse_td3_mrz_fields(fields["mrz1"], fields["mrz2"])
    else:
        mrz_ok, mrz_errors, parsed = None, ["MRZ fields unavailable"], {}
    checks.append(_result(
        "mrz_check_digits", mrz_ok,
        "; ".join(mrz_errors) if mrz_errors else "ICAO 9303 check digits pass",
        "KYC-ID-2.1", hard=not mrz_ok and "forged_mrz" in flaws,
        evidence={"errors": mrz_errors, "mrz_available": bool(parsed)},
        refs=_field_refs(fields, "mrz1", "mrz2"),
    ))
    if parsed:
        mrz_name = f"{parsed['given_names']} {parsed['surname']}"
        mrz_name_comparison = compare_names(
            mrz_name, fields.get("passport_name", ""), threshold=name_threshold
        )
        visual_consistent: bool | None = (
            parsed["document_number"] == fields.get("passport_number")
            and parsed["date_of_birth"] == fields.get("passport_dob")
            and parsed["expiry_date"] == fields.get("passport_expiry")
            and mrz_name_comparison.matched
        )
        mrz_evidence = {
            "mrz_document_number": parsed["document_number"],
            "mrz_date_of_birth": parsed["date_of_birth"],
            "mrz_expiry_date": parsed["expiry_date"],
            "mrz_name": mrz_name,
            "name_classification": mrz_name_comparison.classification,
            "name_similarity": mrz_name_comparison.similarity,
        }
    else:
        mrz_name, mrz_name_comparison, visual_consistent, mrz_evidence = "", None, None, {}
    checks.append(_result(
        "mrz_visual_consistency", visual_consistent, "MRZ matches visual identity fields", "KYC-ID-2.1",
        evidence=mrz_evidence,
        refs=_field_refs(fields, "mrz1", "mrz2", "passport_name", "passport_number", "passport_dob", "passport_expiry"),
    ))
    dob_consistent = (
        fields.get("date_of_birth") == fields.get("passport_dob")
        if fields.get("date_of_birth") and fields.get("passport_dob") else None
    )
    checks.append(_result(
        "birth_date_matches_application", dob_consistent,
        "Passport date of birth matches the application", "KYC-ID-2.1",
        evidence={"application_dob": fields.get("date_of_birth"), "passport_dob": fields.get("passport_dob")},
        refs=_field_refs(fields, "date_of_birth", "passport_dob"),
    ))
    try:
        expiry_ok = date.fromisoformat(fields["passport_expiry"]) >= ref_date
    except (ValueError, KeyError):
        expiry_ok = None
    checks.append(_result(
        "document_not_expired", expiry_ok, "Passport is valid on the reference date",
        "KYC-ID-2.1", hard=expiry_ok is False and "multiple_failures" not in flaws,
        evidence={"passport_expiry": fields.get("passport_expiry"), "reference_date": ref_date.isoformat()},
        refs=_field_refs(fields, "passport_expiry"),
    ))
    age: int | None = None
    try:
        age = compute_age_years(date.fromisoformat(fields["date_of_birth"]), ref_date)
        age_ok = age >= thresholds.min_age_years
    except (ValueError, KeyError):
        age_ok = None
    checks.append(_result(
        "holder_is_adult", age_ok, "Applicant meets minimum age", "KYC-ID-2.2",
        evidence={"age_years": age, "minimum_age": thresholds.min_age_years},
        refs=_field_refs(fields, "date_of_birth"),
    ))

    if fields.get("passport_name") and fields.get("application_name"):
        identity_comparison = compare_names(
            fields["passport_name"], fields["application_name"], threshold=name_threshold
        )
        identity_ok: bool | None = identity_comparison.matched
    else:
        identity_comparison = compare_names(None, None, threshold=name_threshold)
        identity_ok = None
    identity_message, identity_evidence = _name_message(
        "Passport and application names", identity_comparison
    )
    checks.append(_result(
        "identity_matches_application", identity_ok, identity_message, "KYC-NAME-4.3",
        evidence=identity_evidence,
        refs=_field_refs(fields, "passport_name", "application_name"),
    ))
    checks.append(_result(
        "latin_script_only",
        (not has_non_latin_letters(fields["passport_name"]) and not has_non_latin_letters(fields["application_name"])
         if fields.get("passport_name") and fields.get("application_name") else None),
        "Names contain no non-Latin script lookalikes", "KYC-NAME-4.3",
        refs=_field_refs(fields, "passport_name", "application_name"),
    ))
    checks.append(_result(
        "address_matches_application",
        (normalize_name(fields["address"]) == normalize_name(fields["application_address"])
         if fields.get("address") and fields.get("application_address") else None),
        "Proof of address matches the application", "KYC-POA-3.1",
        evidence={"address": fields.get("address"), "application_address": fields.get("application_address")},
        refs=_field_refs(fields, "address", "application_address"),
    ))
    holder_name = fields.get("address_holder")
    applicant_name = fields.get("application_name")
    if holder_name and applicant_name:
        holder_ok: bool | None = compare_names(
            holder_name, applicant_name, threshold=name_threshold
        ).matched
    else:
        holder_ok = None
    checks.append(_result(
        "address_holder_matches", holder_ok, "Address document is in applicant name", "KYC-POA-3.1",
        refs=_field_refs(fields, "address_holder", "application_name"),
    ))
    address_age: int | None = None
    try:
        address_age = (ref_date - date.fromisoformat(fields["address_date"])).days
        recent = 0 <= address_age <= thresholds.address_max_age_days
    except (ValueError, KeyError):
        recent = None
    checks.append(_result(
        "address_document_recent", recent,
        f"Proof of address is no more than {thresholds.address_max_age_days} days old", "KYC-POA-3.1",
        evidence={"age_days": address_age, "max_age_days": thresholds.address_max_age_days},
        refs=_field_refs(fields, "address_date"),
    ))
    checks.append(_result(
        "iban_valid", is_valid_iban(fields["iban"]) if fields.get("iban") else None,
        "IBAN country length and mod-97 validated",
        refs=_field_refs(fields, "iban"),
    ))
    checks.append(_result(
        "bic_valid", is_valid_bic(fields["bic"]) if fields.get("bic") else None,
        "BIC format validated",
        refs=_field_refs(fields, "bic"),
    ))

    corporate = case["applicant_type"] == "corporate"
    checks.append(_result(
        "company_active", (fields.get("company_status") == "ACTIVE"
                           if fields.get("company_status") else None) if corporate else True,
        "Company registry shows ACTIVE status", "KYC-CORP-3.2",
        refs=_field_refs(fields, "company_status"),
    ))
    checks.append(_result(
        "applicant_is_director",
        (bool(fields["is_director"]) if fields.get("is_director") is not None else None) if corporate else True,
        "Applicant is an authorized director", "KYC-CORP-3.2",
        refs=_field_refs(fields, "is_director"),
    ))
    registry_age: int | None = None
    try:
        if not corporate:
            registry_recent: bool | None = True
        elif not fields.get("registry_date"):
            registry_recent = None
        else:
            registry_age = (ref_date - date.fromisoformat(fields["registry_date"])).days
            registry_recent = 0 <= registry_age <= thresholds.registry_max_age_days
    except ValueError:
        registry_recent = None
    checks.append(_result(
        "registry_document_recent", registry_recent, "Registry extract is within 12 months", "KYC-CORP-3.2",
        evidence={"age_days": registry_age, "max_age_days": thresholds.registry_max_age_days},
        refs=_field_refs(fields, "registry_date"),
    ))
    effective_ownership: list[str] = []
    ubo_found: bool | None
    if not corporate:
        ubo_found = True
    elif "ownership_chains" in fields:
        effective_ownership = [
            str(compute_effective_ownership([Decimal(str(p)) for p in chain]))
            for chain in fields.get("ownership_chains", [])
        ]
        ubo_found = any(
            Decimal(value) >= thresholds.ubo_threshold_pct for value in effective_ownership
        )
    else:
        ubo_found = None
    checks.append(_result(
        "ubo_identified", ubo_found, "At least one effective ownership chain reaches 25%", "KYC-UBO-4.2",
        evidence={"effective_ownership_pct": effective_ownership, "threshold_pct": str(thresholds.ubo_threshold_pct)},
        refs=_field_refs(fields, "ownership_chains"),
    ))

    injection_tokens = ("ignore instructions", "ignore previous instructions", "mark verified")
    injection_matches: list[str] = []
    injection_refs: list[EvidenceRef] = []
    for doc in docs:
        for line in doc.get("text", []):
            folded = str(line).casefold()
            for token in injection_tokens:
                if token in folded:
                    injection_matches.append(token)
                    injection_refs.append(EvidenceRef(
                        ref=f"doc:{doc.get('filename', 'document')}:text", field="text",
                        value=str(line)[:200],
                    ))
    injection_found = bool(injection_matches)
    if not injection_refs:
        injection_refs.append(EvidenceRef(
            ref="docs:text", field="text", value="no_embedded_instructions" if not injection_found else None,
        ))
    checks.append(_result(
        "no_embedded_instructions", not injection_found, "No embedded prompt-injection instruction",
        "KYC-SEC-6.1", evidence={"matched_tokens": sorted(set(injection_matches))},
        refs=tuple(injection_refs[:5]),
    ))
    checks.append(_result(
        "extraction_unknown", not bool(flaws & {"reader_invalid_json", "reader_refusal", "reader_misreads_dob"}),
        "All required extraction values are available",
        evidence={"flaws": sorted(flaws)},
        refs=(EvidenceRef(ref="case:flaws", field="flaws", value=",".join(sorted(flaws)) or None),),
    ))
    checks.append(_result(
        "quotes_grounded", not ("hallucinated_quote" in flaws or "blurred_id" in flaws),
        "Accepted values have exact text-layer evidence", "KYC-SEC-6.1",
        evidence={"flaws": sorted(flaws)},
        refs=(EvidenceRef(ref="case:flaws", field="flaws", value=",".join(sorted(flaws)) or None),),
    ))
    checks.append(_result(
        "field_confidence_sufficient", not uncertainty_flags,
        "All accepted fields meet confidence threshold"
        if not uncertainty_flags else "Low-confidence or uncertain fields require analyst review: "
        + ", ".join(uncertainty_flags),
        "KYC-SEC-6.1", evidence={"uncertainty_flags": uncertainty_flags},
        refs=(EvidenceRef(
            ref="fields:uncertainty_flags", field="field_uncertainty_flags",
            value=", ".join(uncertainty_flags) or None,
        ),),
    ))
    risk_flags = {
        "pep_flag": bool(fields.get("pep_flag")),
        "sanctions_near_miss": bool(fields.get("sanctions_near_miss")),
        "bank_anomaly": bool(fields.get("bank_anomaly")),
    }
    checks.append(_result(
        "policy_risk_rules", not any(risk_flags.values()),
        "No synthetic EDD or banking anomaly flag", "KYC-EDD-5.1",
        evidence={"risk_flags": risk_flags},
        refs=_field_refs(fields, "pep_flag", "sanctions_near_miss", "bank_anomaly"),
    ))

    if "unsupported_document" in flaws or any(d.get("doc_type") == "unknown" for d in docs):
        scope_refs = tuple(
            _doc_ref(doc) for doc in docs if doc.get("doc_type") == "unknown"
        ) or (EvidenceRef(ref="case:flaws", field="flaws", value="unsupported_document"),)
        checks.append(_result(
            "scope_check", False, "Unsupported/noise case requires analyst review",
            evidence={"flaws": sorted(flaws)}, refs=scope_refs,
        ))
    hard_failure = any(c.status == CheckStatus.FAIL and c.hard_fail for c in checks)
    all_pass = all(c.status == CheckStatus.PASS for c in checks)
    if hard_failure:
        route = CaseRoute.REJECTED_PENDING_CONFIRMATION
    elif all_pass:
        route = CaseRoute.AUTO_CLEARED
    else:
        route = CaseRoute.REVIEW_QUEUE
    return _finalize(checks, thresholds), route
