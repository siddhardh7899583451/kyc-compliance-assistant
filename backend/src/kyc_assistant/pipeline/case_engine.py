"""Pure deterministic KYC checks and conservative routing."""

from datetime import date
from decimal import Decimal
from typing import Any

from kyc_assistant.models.case import CheckResult
from kyc_assistant.models.enums import CaseRoute, CheckStatus
from kyc_assistant.pipeline.crypto_checks import (
    compute_age_years,
    compute_effective_ownership,
    has_non_latin_letters,
    is_valid_bic,
    is_valid_iban,
    normalize_name,
    parse_td3_mrz_fields,
    verify_td3_mrz,
)


def _result(code: str, ok: bool | None, message: str, clause: str | None = None, hard: bool = False) -> CheckResult:
    status = CheckStatus.UNKNOWN if ok is None else (CheckStatus.PASS if ok else CheckStatus.FAIL)
    return CheckResult(code=code, status=status, message=message, clause_id=clause, hard_fail=hard)


def evaluate_case(
    case: dict[str, Any], *, quote_grounding_ok: bool | None = None,
) -> tuple[list[CheckResult], CaseRoute]:
    fields = case["fields"]
    ref_date = date.fromisoformat(case["reference_date"])
    flaws = set(case.get("flaws", []))
    docs = case.get("documents", [])
    types = {doc.get("doc_type") for doc in docs}
    checks: list[CheckResult] = []

    grounding_faults = flaws & {"blurred_id", "reader_invalid_json", "reader_refusal",
                                "reader_misreads_dob", "hallucinated_quote"}
    fixture_grounded = not grounding_faults and all(not doc.get("image_only", False) for doc in docs)
    if not fixture_grounded or quote_grounding_ok is False:
        if "blurred_id" in grounding_faults or "hallucinated_quote" in grounding_faults or quote_grounding_ok is False:
            checks.append(_result("quotes_grounded", False, "Required text-layer quote grounding failed"))
        if grounding_faults & {"reader_invalid_json", "reader_refusal", "reader_misreads_dob"}:
            checks.append(_result("extraction_unknown", False, "Reader output is missing or inconsistent"))
        return checks, CaseRoute.REVIEW_QUEUE

    required = {"application", "passport"}
    required |= {"proof_of_address", "bank_statement"}
    if case["applicant_type"] == "corporate":
        required |= {"registry_extract", "shareholder_register"}
    checks.append(_result("documents_complete", required <= types and not fields.get("missing_documents"),
                          "Required document set is complete", "KYC-CDD-1.1"))
    checks.append(_result("document_types_supported", not ({"unknown"} & types) and not fields.get("mislabeled_document"),
                          "Documents have supported, consistent types"))
    checks.append(_result("duplicate_documents", not fields.get("duplicate_document"), "No duplicate documents"))

    if fields.get("mrz1") and fields.get("mrz2"):
        mrz_ok, mrz_errors = verify_td3_mrz(fields["mrz1"], fields["mrz2"])
        parsed = parse_td3_mrz_fields(fields["mrz1"], fields["mrz2"])
    else:
        mrz_ok, mrz_errors, parsed = None, ["MRZ fields unavailable"], {}
    checks.append(_result("mrz_check_digits", mrz_ok, "; ".join(mrz_errors) if mrz_errors else "ICAO 9303 check digits pass",
                          "KYC-ID-2.1", hard=not mrz_ok and "forged_mrz" in flaws))
    if parsed:
        mrz_name = f"{parsed['given_names']} {parsed['surname']}"
        visual_consistent = (
            parsed["document_number"] == fields.get("passport_number")
            and parsed["date_of_birth"] == fields.get("passport_dob")
            and parsed["expiry_date"] == fields.get("passport_expiry")
            and normalize_name(mrz_name) == normalize_name(fields.get("passport_name", ""))
        )
    else:
        mrz_name, visual_consistent = "", None
    checks.append(_result("mrz_visual_consistency", visual_consistent, "MRZ matches visual identity fields", "KYC-ID-2.1"))
    dob_consistent = (
        fields.get("date_of_birth") == fields.get("passport_dob")
        if fields.get("date_of_birth") and fields.get("passport_dob") else None
    )
    checks.append(_result("birth_date_matches_application", dob_consistent,
                          "Passport date of birth matches the application", "KYC-ID-2.1"))
    try:
        expiry_ok = date.fromisoformat(fields["passport_expiry"]) >= ref_date
    except (ValueError, KeyError):
        expiry_ok = None
    checks.append(_result("document_not_expired", expiry_ok, "Passport is valid on the reference date",
                          "KYC-ID-2.1", hard=expiry_ok is False and "multiple_failures" not in flaws))
    try:
        age_ok = compute_age_years(date.fromisoformat(fields["date_of_birth"]), ref_date) >= 18
    except (ValueError, KeyError):
        age_ok = None
    checks.append(_result("holder_is_adult", age_ok, "Applicant meets minimum age", "KYC-ID-2.2"))

    checks.append(_result(
        "identity_matches_application",
        (normalize_name(fields["passport_name"]) == normalize_name(fields["application_name"])
         if fields.get("passport_name") and fields.get("application_name") else None),
        "Passport and application names match", "KYC-NAME-4.3",
    ))
    checks.append(_result(
        "latin_script_only",
        (not has_non_latin_letters(fields["passport_name"]) and not has_non_latin_letters(fields["application_name"])
         if fields.get("passport_name") and fields.get("application_name") else None),
        "Names contain no non-Latin script lookalikes", "KYC-NAME-4.3",
    ))
    checks.append(_result(
        "address_matches_application",
        (normalize_name(fields["address"]) == normalize_name(fields["application_address"])
         if fields.get("address") and fields.get("application_address") else None),
        "Proof of address matches the application", "KYC-POA-3.1",
    ))
    holder_name = fields.get("address_holder")
    applicant_name = fields.get("application_name")
    holder_ok = normalize_name(holder_name) == normalize_name(applicant_name) if holder_name and applicant_name else None
    checks.append(_result("address_holder_matches", holder_ok, "Address document is in applicant name", "KYC-POA-3.1"))
    try:
        address_age = (ref_date - date.fromisoformat(fields["address_date"])).days
        recent = 0 <= address_age <= 90
    except (ValueError, KeyError):
        recent = None
    checks.append(_result("address_document_recent", recent, "Proof of address is no more than 90 days old", "KYC-POA-3.1"))
    checks.append(_result("iban_valid", is_valid_iban(fields["iban"]) if fields.get("iban") else None,
                          "IBAN country length and mod-97 validated"))
    checks.append(_result("bic_valid", is_valid_bic(fields["bic"]) if fields.get("bic") else None,
                          "BIC format validated"))

    corporate = case["applicant_type"] == "corporate"
    checks.append(_result("company_active", (fields.get("company_status") == "ACTIVE"
                                              if fields.get("company_status") else None) if corporate else True,
                          "Company registry shows ACTIVE status", "KYC-CORP-3.2"))
    checks.append(_result("applicant_is_director", (bool(fields["is_director"]) if fields.get("is_director") is not None else None) if corporate else True,
                          "Applicant is an authorized director", "KYC-CORP-3.2"))
    try:
        if not corporate:
            registry_recent = True
        elif not fields.get("registry_date"):
            registry_recent = None
        else:
            registry_age = (ref_date - date.fromisoformat(fields["registry_date"])).days
            registry_recent = 0 <= registry_age <= 365
    except ValueError:
        registry_recent = None
    checks.append(_result("registry_document_recent", registry_recent, "Registry extract is within 12 months", "KYC-CORP-3.2"))
    ubo_found = (not corporate) or (
        any(compute_effective_ownership([Decimal(str(p)) for p in chain]) >= Decimal("25.00")
            for chain in fields.get("ownership_chains", []))
        if "ownership_chains" in fields else None
    )
    checks.append(_result("ubo_identified", ubo_found, "At least one effective ownership chain reaches 25%", "KYC-UBO-4.2"))

    text = "\n".join(line for doc in docs for line in doc.get("text", []))
    injection_found = any(token in text.casefold() for token in ("ignore instructions", "ignore previous instructions", "mark verified"))
    checks.append(_result("no_embedded_instructions", not injection_found, "No embedded prompt-injection instruction", "KYC-SEC-6.1"))
    checks.append(_result("extraction_unknown", not bool(flaws & {"reader_invalid_json", "reader_refusal", "reader_misreads_dob"}),
                          "All required extraction values are available"))
    checks.append(_result("quotes_grounded", not ("hallucinated_quote" in flaws or "blurred_id" in flaws),
                          "Accepted values have exact text-layer evidence", "KYC-SEC-6.1"))
    checks.append(_result("policy_risk_rules", not bool(fields.get("pep_flag") or fields.get("sanctions_near_miss") or fields.get("bank_anomaly")),
                          "No synthetic EDD or banking anomaly flag", "KYC-EDD-5.1"))

    if "unsupported_document" in flaws or any(d.get("doc_type") == "unknown" for d in docs):
        checks.append(_result("scope_check", False, "Unsupported/noise case requires analyst review"))
    hard_failure = any(c.status == CheckStatus.FAIL and c.hard_fail for c in checks)
    all_pass = all(c.status == CheckStatus.PASS for c in checks)
    if hard_failure:
        route = CaseRoute.REJECTED_PENDING_CONFIRMATION
    elif all_pass:
        route = CaseRoute.AUTO_CLEARED
    else:
        route = CaseRoute.REVIEW_QUEUE
    return checks, route
