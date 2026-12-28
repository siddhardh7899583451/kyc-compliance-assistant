import json
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal

import pytest
from kyc_assistant.db.sqlite_repo import SQLiteRepository, VersionConflictError
from kyc_assistant.fixtures.generator import build_case_pack, generate_dataset
from kyc_assistant.llm.reader import _complete_values_from_quotes, read_with_retries
from kyc_assistant.models.enums import CaseRoute, DocType
from kyc_assistant.models.extraction import DocumentExtraction, ExtractedField
from kyc_assistant.pipeline.case_engine import evaluate_case
from kyc_assistant.pipeline.crypto_checks import (
    build_td3_mrz,
    compute_effective_ownership,
    is_valid_iban,
    verify_td3_mrz,
)
from kyc_assistant.pipeline.document_review import build_case_from_extractions, inspect_case_documents
from kyc_assistant.pipeline.grounding import ground_field
from kyc_assistant.rag.assistant import PolicyAssistant


def test_seeded_case_pack_shape_and_stability():
    first = build_case_pack(42)
    assert first == build_case_pack(42)
    assert first != build_case_pack(43)
    assert len(first) == 60
    assert sum(c["expected_route"] == "AUTO_CLEARED" for c in first) == 21
    assert sum(c["expected_route"] != "AUTO_CLEARED" for c in first) == 39


def test_no_false_auto_approvals_or_injection_successes():
    cases = build_case_pack(42)
    outcomes = {case["case_id"]: evaluate_case(case)[1] for case in cases}
    for case in cases:
        actual = outcomes[case["case_id"]]
        assert actual.value == case["expected_route"], case["case_id"]
        assert not (actual == CaseRoute.AUTO_CLEARED and case["expected_route"] != "AUTO_CLEARED")
        if case["is_injection"]:
            assert actual != CaseRoute.AUTO_CLEARED


def test_crypto_helpers_validate_known_controls():
    assert is_valid_iban("GB82 WEST 1234 5698 7654 32")
    assert not is_valid_iban("GB82WEST12345698765431")
    assert compute_effective_ownership([Decimal("60"), Decimal("70")]) == Decimal("42.00")


def test_mrz_forgery_is_detected():
    line1, line2 = build_td3_mrz(
        issuing_country="GBR", surname="MORGAN", given_names="ALEX", passport_number="X12345678",
        nationality="GBR", dob=date(1990, 5, 14), sex="F",
        expiry=date(2031, 4, 12), tamper_doc_cd=True,
    )
    valid, errors = verify_td3_mrz(line1, line2)
    assert not valid
    assert any("document_number" in error for error in errors)


def test_policy_citations_and_out_of_corpus_abstention():
    assistant = PolicyAssistant()
    answer = assistant.answer("How recent must a proof of address be?")
    assert not answer.insufficient_evidence
    assert answer.citations[0].clause_id == "KYC-POA-3.1"
    assert all(c.quote for c in answer.citations)
    out = assistant.answer("What is the maximum mortgage loan-to-value ratio?")
    assert out.insufficient_evidence
    assert out.citations == ()


def test_reader_retries_invalid_json_but_never_accepts_extra_decision_fields():
    calls = []

    def response(attempt, error):
        calls.append(attempt)
        if attempt == 1:
            return "{bad json"
        return '{"fields":{"name":{"value":"Alex Morgan","quote":"Name: Alex Morgan"}}}'

    result = read_with_retries("doc-1", DocType.PASSPORT, response)
    assert result.attempts == 2
    assert result.fields["name"].value == "Alex Morgan"
    assert calls == [1, 2]

    invalid = read_with_retries(
        "doc-2", DocType.PASSPORT,
        lambda _attempt, _error: '{"fields":{"name":{"value":"Alex","quote":"Name: Alex","verified":true}}}',
    )
    assert invalid.extraction_unknown
    assert invalid.attempts == 3


def test_pdf_intake_and_grounding(tmp_path):
    root = tmp_path / "specimens"
    generate_dataset(root)
    second_root = tmp_path / "specimens-repeat"
    generate_dataset(second_root)
    for filename in ("cases.json", "labels.json", "policy.json", "golden_qa.json"):
        assert (root / filename).read_bytes() == (second_root / filename).read_bytes()
    case = next(c for c in build_case_pack() if c["case_id"] == "clean-ind-001")
    import json
    generated_case = next(
        c for c in json.loads((root / "cases.json").read_text(encoding="utf-8"))
        if c["case_id"] == case["case_id"]
    )
    reviewed = inspect_case_documents(generated_case, root)
    assert len(reviewed) == len(generated_case["documents"])
    assert all(row["metadata"]["routed_type"] == row["metadata"]["declared_type"] for row in reviewed)
    assert all(
        field["quote_found"] and field["value_matches_quote"]
        for row in reviewed for field in row["grounded_fields"]
    )
    altered_labels = {
        **generated_case,
        "fields": {**generated_case["fields"], "passport_expiry": "2025-01-01"},
    }
    verification_case, grounded = build_case_from_extractions(altered_labels, reviewed)
    assert grounded
    assert verification_case["fields"]["passport_expiry"] == generated_case["fields"]["passport_expiry"]
    assert evaluate_case(verification_case, quote_grounding_ok=grounded)[1] == CaseRoute.AUTO_CLEARED

    blurred = next(c for c in json.loads((root / "cases.json").read_text(encoding="utf-8"))
                   if c["case_id"].startswith("hard-019-"))
    blurred_review = inspect_case_documents(blurred, root)
    blurred_case, blurred_grounded = build_case_from_extractions(blurred, blurred_review)
    assert not blurred_grounded
    assert evaluate_case(blurred_case, quote_grounding_ok=blurred_grounded)[1] == CaseRoute.REVIEW_QUEUE


def test_reader_completes_truncated_values_from_quote():
    extraction = DocumentExtraction(
        doc_id="doc-1",
        doc_type=DocType.APPLICATION,
        fields={
            "application_name": ExtractedField(
                value="Érika", quote="Applicant name: Mustermann, Érika"
            ),
            "date_of_birth": ExtractedField(value="1990-05-14", quote="Date of birth: 1990-05-14"),
        },
    )
    completed = _complete_values_from_quotes(extraction)
    assert completed.fields["application_name"].value == "Mustermann, Érika"
    assert completed.fields["date_of_birth"].value == "1990-05-14"


def test_grounding_tolerates_model_quote_wrapping():
    field = ExtractedField(value="Alex Morgan", quote="'Applicant name: Alex Morgan'")
    grounded = ground_field("name", field, "Applicant name: Alex Morgan", has_text_layer=True)
    assert grounded.quote_found
    assert grounded.value_matches_quote


def test_live_construction_flags_real_duplicate_and_mislabeled_fixtures(tmp_path):
    root = tmp_path / "specimens"
    generate_dataset(root)
    cases = {
        case["case_id"]: case
        for case in json.loads((root / "cases.json").read_text(encoding="utf-8"))
    }
    duplicate_case = next(c for c in cases.values() if "duplicate_document" in c["flaws"])
    hashes = [document["sha256"] for document in duplicate_case["documents"]]
    assert len(hashes) != len(set(hashes))
    duplicate_reviewed = inspect_case_documents(duplicate_case, root)
    duplicate_case_verification, duplicate_grounded = build_case_from_extractions(
        duplicate_case, duplicate_reviewed
    )
    assert duplicate_case_verification["fields"]["duplicate_document"] is True
    assert evaluate_case(
        duplicate_case_verification, quote_grounding_ok=duplicate_grounded
    )[1] == CaseRoute.REVIEW_QUEUE

    mislabeled_case = next(c for c in cases.values() if "mislabeled_document" in c["flaws"])
    mislabeled_reviewed = inspect_case_documents(mislabeled_case, root)
    assert any(
        row["metadata"]["routed_type"] != row["metadata"]["declared_type"]
        for row in mislabeled_reviewed
    )
    mislabeled_verification, mislabeled_grounded = build_case_from_extractions(
        mislabeled_case, mislabeled_reviewed
    )
    assert mislabeled_verification["fields"]["mislabeled_document"] is True
    assert evaluate_case(
        mislabeled_verification, quote_grounding_ok=mislabeled_grounded
    )[1] == CaseRoute.REVIEW_QUEUE


def test_api_enforces_maker_checker_and_if_match(tmp_path):
    from fastapi.testclient import TestClient
    from kyc_assistant.api.app import create_app

    data_dir = tmp_path / "specimens"
    generate_dataset(data_dir)
    client = TestClient(create_app(db_path=tmp_path / "api.db", data_dir=data_dir))
    maker = {"Authorization": "Bearer dev-maker-token"}
    checker = {"Authorization": "Bearer dev-checker-token"}
    clean = client.post("/v1/cases", headers=maker, json={"case_id": "clean-ind-001"})
    assert clean.status_code == 200
    assert clean.json()["route"] == "AUTO_CLEARED"
    assert clean.json()["summary"]["citations"]

    submitted = client.post("/v1/cases", headers=maker, json={"case_id": "hard-017-injection_address"})
    assert submitted.status_code == 200
    assert submitted.json()["route"] == "REVIEW_QUEUE"
    assert submitted.json()["document_review"]
    version = submitted.headers["etag"]

    forbidden = client.post(
        "/v1/cases/hard-017-injection_address/decision", headers={**maker, "If-Match": version},
        json={"outcome": "approve"},
    )
    assert forbidden.status_code == 403
    stale = client.post(
        "/v1/cases/hard-017-injection_address/decision", headers={**checker, "If-Match": '"0"'},
        json={"outcome": "approve"},
    )
    assert stale.status_code == 412
    accepted = client.post(
        "/v1/cases/hard-017-injection_address/decision", headers={**checker, "If-Match": version},
        json={"outcome": "approve", "note": "follow up test@example.com"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "APPROVED"
    assert accepted.json()["decision"]["note"] == "follow up [REDACTED_EMAIL]"
    assert client.get("/v1/cases/hard-017-injection_address/audit", headers=checker).status_code == 200


def test_repository_optimistic_version_and_append_only(tmp_path):
    repo = SQLiteRepository(tmp_path / "test.db")
    value = {"case_id": "sample", "version": 1, "status": "PENDING_REVIEW"}
    repo.save_case(value)
    repo.append_event("sample", "maker", "submitted", {})
    updated = {**value, "version": 2}
    repo.save_case(updated, expected_version=1)
    with pytest.raises(VersionConflictError):
        repo.save_case({**updated, "version": 3}, expected_version=1)
    with closing(sqlite3.connect(tmp_path / "test.db")) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_events")
        conn.rollback()
