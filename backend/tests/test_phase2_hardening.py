"""Phase 2 hardening tests: safe intake, uncertainty flags, audit metadata, explainable identity."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import Any

import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient
from kyc_assistant.api.app import create_app
from kyc_assistant.config.thresholds import DEFAULT_THRESHOLDS, PolicyThresholds
from kyc_assistant.db.sqlite_repo import SQLiteRepository
from kyc_assistant.fixtures.custom_samples import KycSampleInput, build_custom_kyc_case
from kyc_assistant.fixtures.generator import build_case_pack, generate_dataset
from kyc_assistant.fixtures.pdf_builder import render_specimen_pdf
from kyc_assistant.llm.reader import ScriptedReader
from kyc_assistant.models.case import AuditMetadata
from kyc_assistant.models.enums import CaseRoute, CheckStatus, DocType, GroundingMode, UncertaintyFlag
from kyc_assistant.models.extraction import DocumentExtraction, ExtractedField
from kyc_assistant.pipeline.case_engine import evaluate_case
from kyc_assistant.pipeline.crypto_checks import compare_names
from kyc_assistant.pipeline.document_review import (
    build_audit_metadata,
    build_case_from_extractions,
    inspect_case_documents,
    resolve_audit_metadata,
)
from kyc_assistant.pipeline.grounding import ground_field
from kyc_assistant.pipeline.intake import detect_suspicious_pdf_constructs, inspect_pdf
from pydantic import ValidationError


@pytest.fixture(scope="module")
def seeded_data_dir(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("phase2-specimens") / "specimens"
    generate_dataset(root)
    yield root


def _clean_case() -> dict[str, Any]:
    return deepcopy(next(case for case in build_case_pack(42) if case["expected_route"] == "AUTO_CLEARED"))


class _CorruptingReader:
    """Wrap ScriptedReader and corrupt the application name while keeping the quote intact."""

    def __init__(self, inner: ScriptedReader) -> None:
        self.inner = inner

    def read(self, doc_id: str, doc_type: DocType, text: str) -> DocumentExtraction:
        extraction = self.inner.read(doc_id, doc_type, text)
        if doc_type == DocType.APPLICATION and "name" in extraction.fields:
            fields = dict(extraction.fields)
            original = fields["name"]
            fields["name"] = ExtractedField(value="Wrong Name", quote=original.quote)
            extraction = extraction.model_copy(update={"fields": fields})
        return extraction


# --- Goal 1: document intake and security hardening ---


def test_intake_rejects_empty_non_pdf_oversized_and_too_many_pages(tmp_path: Path) -> None:
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        inspect_pdf(empty, enable_ocr=False)

    fake = tmp_path / "fake.pdf"
    fake.write_bytes(b"not a pdf at all")
    with pytest.raises(ValueError, match="not a PDF"):
        inspect_pdf(fake, enable_ocr=False)

    real = tmp_path / "real.pdf"
    render_specimen_pdf(real, "Specimen passport", ["Name: Erika Mustermann"])
    with pytest.raises(ValueError, match="byte intake limit"):
        inspect_pdf(real, max_bytes=10, enable_ocr=False)

    many = tmp_path / "many.pdf"
    with fitz.open() as document:
        for index in range(3):
            page = document.new_page()
            page.insert_text((72, 72), f"SPECIMEN page {index + 1}")
        document.save(many)

    with pytest.raises(ValueError, match="maximum page count"):
        inspect_pdf(many, max_pages=2, enable_ocr=False)
    with pytest.raises(ValueError, match="maximum page count"):
        inspect_pdf(many, thresholds=PolicyThresholds(max_document_pages=2), enable_ocr=False)
    allowed, _ = inspect_pdf(
        many, thresholds=PolicyThresholds(max_document_pages=3), enable_ocr=False
    )
    assert allowed.page_count == 3
    assert allowed.intake_warnings == ()


def test_max_document_pages_env_is_configurable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    many = tmp_path / "many.pdf"
    with fitz.open() as document:
        for index in range(3):
            page = document.new_page()
            page.insert_text((72, 72), f"SPECIMEN page {index + 1}")
        document.save(many)

    monkeypatch.delenv("KYC_MAX_DOCUMENT_PAGES", raising=False)
    monkeypatch.delenv("MAX_DOCUMENT_PAGES", raising=False)
    monkeypatch.setenv("KYC_MAX_DOCUMENT_PAGES", "2")
    with pytest.raises(ValueError, match="maximum page count"):
        inspect_pdf(many, enable_ocr=False)

    monkeypatch.delenv("KYC_MAX_DOCUMENT_PAGES", raising=False)
    monkeypatch.setenv("MAX_DOCUMENT_PAGES", "2")
    with pytest.raises(ValueError, match="maximum page count"):
        inspect_pdf(many, enable_ocr=False)

    # Invalid or non-positive env values fall back to the configured threshold.
    monkeypatch.setenv("MAX_DOCUMENT_PAGES", "not-a-number")
    meta, _ = inspect_pdf(many, enable_ocr=False)
    assert meta.page_count == 3


def test_suspicious_pdf_constructs_are_flagged_and_documents_are_kept(tmp_path: Path) -> None:
    clean = tmp_path / "clean.pdf"
    render_specimen_pdf(clean, "Specimen passport", ["Name: Erika Mustermann"])
    clean_meta, _ = inspect_pdf(clean, declared_type=DocType.PASSPORT, enable_ocr=False)
    assert clean_meta.intake_warnings == ()
    assert clean_meta.suspicious_keywords == ()
    assert detect_suspicious_pdf_constructs(clean.read_bytes()) == ()

    raw = clean.read_bytes()
    marker = raw.rfind(b"%%EOF")
    assert marker > 0
    suspicious_payload = b"% /JavaScript /JS /OpenAction /Launch /EmbeddedFile\n"
    suspicious = tmp_path / "suspicious.pdf"
    suspicious.write_bytes(raw[:marker] + suspicious_payload + raw[marker:])

    meta, text = inspect_pdf(suspicious, declared_type=DocType.PASSPORT, enable_ocr=False)
    expected = ("JavaScript", "JS", "OpenAction", "Launch", "EmbeddedFile")
    assert meta.suspicious_keywords == expected
    assert len(meta.intake_warnings) == len(expected)
    assert all(keyword in " ".join(meta.intake_warnings) for keyword in expected)
    # The document is surfaced, never silently dropped.
    assert "Name: Erika Mustermann" in text
    assert meta.page_count == 1


def test_suspicious_document_warning_routes_case_to_review(tmp_path: Path) -> None:
    root = tmp_path / "specimens"
    rendered = build_custom_kyc_case(
        KycSampleInput(), case_id="custom-kyc-p2-intake", data_root=root
    )
    application_index = next(
        index for index, doc in enumerate(rendered["documents"])
        if doc["doc_type"] == "application"
    )
    application = rendered["documents"][application_index]
    path = root / application["path"]
    raw = path.read_bytes()
    marker = raw.rfind(b"%%EOF")
    path.write_bytes(raw[:marker] + b"% /JavaScript /OpenAction\n" + raw[marker:])

    reviewed = inspect_case_documents(rendered, root, enable_ocr=False)
    assert len(reviewed) == len(rendered["documents"])
    flagged = reviewed[application_index]
    assert flagged["metadata"]["suspicious_keywords"] == ["JavaScript", "OpenAction"]
    assert flagged["metadata"]["intake_warnings"]

    verification_case, grounded = build_case_from_extractions(rendered, reviewed)
    assert not grounded
    assert verification_case["fields"]["intake_warnings"]
    checks, route = evaluate_case(verification_case, quote_grounding_ok=grounded)
    assert route == CaseRoute.REVIEW_QUEUE
    intake_check = next(check for check in checks if check.code == "document_intake_safe")
    assert intake_check.status == CheckStatus.FAIL
    assert intake_check.rule_id == "KYC-SEC-001"
    assert intake_check.evidence_refs
    assert "JavaScript" in (intake_check.evidence_refs[0].value or "")


# --- Goal 2: field-level confidence and uncertainty handling ---


def test_grounding_text_layer_is_high_confidence_and_flags_mismatches() -> None:
    ok = ground_field(
        "name",
        ExtractedField(value="Erika Mustermann", quote="Applicant name: Erika Mustermann"),
        "Applicant name: Erika Mustermann",
        has_text_layer=True,
    )
    assert ok.confidence == 1.0
    assert ok.uncertainty_flags == ()
    assert ok.uncertainty_reasons == ()

    mismatch = ground_field(
        "name",
        ExtractedField(value="Wrong Name", quote="Applicant name: Erika Mustermann"),
        "Applicant name: Erika Mustermann",
        has_text_layer=True,
    )
    assert mismatch.quote_found and not mismatch.value_matches_quote
    assert mismatch.confidence < DEFAULT_THRESHOLDS.field_confidence_threshold
    assert UncertaintyFlag.VALUE_NOT_IN_QUOTE.value in mismatch.uncertainty_flags
    assert UncertaintyFlag.LOW_FIELD_CONFIDENCE.value in mismatch.uncertainty_flags
    assert mismatch.uncertainty_reasons
    assert len(mismatch.uncertainty_reasons) == len(mismatch.uncertainty_flags)

    missing = ground_field(
        "name",
        ExtractedField(value="Erika Mustermann", quote="Name: Not In Text"),
        "Applicant name: Erika Mustermann",
        has_text_layer=True,
    )
    assert not missing.quote_found
    assert UncertaintyFlag.QUOTE_NOT_FOUND.value in missing.uncertainty_flags
    assert UncertaintyFlag.LOW_FIELD_CONFIDENCE.value in missing.uncertainty_flags
    assert missing.confidence == 0.0


def test_grounding_ocr_confidence_thresholds_are_configurable() -> None:
    field = ExtractedField(value="Erika Mustermann", quote="Name: Erika Mustermann")
    text = "Name: Erika Mustermann"

    low = ground_field(
        "name", field, text, has_text_layer=False, ocr_confidence=40.0
    )
    assert low.grounding_mode == GroundingMode.OCR_FUZZY
    assert UncertaintyFlag.OCR_FUZZY_GROUNDING.value in low.uncertainty_flags
    assert UncertaintyFlag.LOW_OCR_CONFIDENCE.value in low.uncertainty_flags
    assert UncertaintyFlag.LOW_FIELD_CONFIDENCE.value in low.uncertainty_flags
    assert low.confidence < DEFAULT_THRESHOLDS.field_confidence_threshold
    assert any("OCR confidence" in reason for reason in low.uncertainty_reasons)

    unavailable = ground_field(
        "name", field, text, has_text_layer=False, ocr_confidence=None
    )
    assert UncertaintyFlag.OCR_CONFIDENCE_UNAVAILABLE.value in unavailable.uncertainty_flags
    assert UncertaintyFlag.LOW_FIELD_CONFIDENCE.value in unavailable.uncertainty_flags

    high = ground_field(
        "name", field, text, has_text_layer=False, ocr_confidence=95.0
    )
    assert high.uncertainty_flags == (UncertaintyFlag.OCR_FUZZY_GROUNDING.value,)
    assert high.confidence >= DEFAULT_THRESHOLDS.field_confidence_threshold

    strict = PolicyThresholds(field_confidence_threshold=0.99, ocr_min_confidence=99.0)
    strict_high = ground_field(
        "name", field, text, has_text_layer=False, ocr_confidence=95.0, thresholds=strict
    )
    assert UncertaintyFlag.LOW_OCR_CONFIDENCE.value in strict_high.uncertainty_flags
    assert UncertaintyFlag.LOW_FIELD_CONFIDENCE.value in strict_high.uncertainty_flags
    assert strict_high.confidence < strict.field_confidence_threshold

    lenient = PolicyThresholds(field_confidence_threshold=0.50, ocr_min_confidence=30.0)
    lenient_low = ground_field(
        "name", field, text, has_text_layer=False, ocr_confidence=40.0, thresholds=lenient
    )
    assert lenient_low.uncertainty_flags == (UncertaintyFlag.OCR_FUZZY_GROUNDING.value,)
    assert lenient_low.confidence >= lenient.field_confidence_threshold


def test_uncertainty_flags_route_case_to_review_but_clean_case_stays_auto_cleared() -> None:
    clean = _clean_case()
    clean_checks, clean_route = evaluate_case(clean)
    assert clean_route == CaseRoute.AUTO_CLEARED
    confidence_check = next(
        check for check in clean_checks if check.code == "field_confidence_sufficient"
    )
    assert confidence_check.status == CheckStatus.PASS
    assert confidence_check.evidence == {"uncertainty_flags": []}

    flagged = _clean_case()
    flagged["fields"]["field_uncertainty_flags"] = [
        UncertaintyFlag.LOW_FIELD_CONFIDENCE.value,
        UncertaintyFlag.OCR_FUZZY_GROUNDING.value,
    ]
    checks, route = evaluate_case(flagged, quote_grounding_ok=True)
    assert route == CaseRoute.REVIEW_QUEUE
    failed = next(check for check in checks if check.code == "field_confidence_sufficient")
    assert failed.status == CheckStatus.FAIL
    assert failed.rule_id == "KYC-EXT-002"
    assert failed.evidence["uncertainty_flags"] == [
        UncertaintyFlag.LOW_FIELD_CONFIDENCE.value,
        UncertaintyFlag.OCR_FUZZY_GROUNDING.value,
    ]
    assert failed.evidence_refs


def test_document_review_surfaces_low_confidence_field_flags(tmp_path: Path) -> None:
    root = tmp_path / "specimens"
    rendered = build_custom_kyc_case(
        KycSampleInput(), case_id="custom-kyc-p2-confidence", data_root=root
    )
    clean_review = inspect_case_documents(rendered, root, enable_ocr=False)
    for item in clean_review:
        for field in item["grounded_fields"]:
            assert field["confidence"] == 1.0
            assert field["uncertainty_flags"] == []

    reviewed = inspect_case_documents(
        rendered, root, reader=_CorruptingReader(ScriptedReader()), enable_ocr=False
    )
    application = next(
        item for item in reviewed if item["metadata"]["declared_type"] == DocType.APPLICATION
    )
    name_field = next(
        field for field in application["grounded_fields"] if field["field_name"] == "name"
    )
    assert name_field["confidence"] < DEFAULT_THRESHOLDS.field_confidence_threshold
    assert UncertaintyFlag.VALUE_NOT_IN_QUOTE.value in name_field["uncertainty_flags"]
    assert name_field["uncertainty_reasons"]

    verification_case, grounded = build_case_from_extractions(rendered, reviewed)
    assert not grounded
    flags = verification_case["fields"]["field_uncertainty_flags"]
    assert UncertaintyFlag.VALUE_NOT_IN_QUOTE.value in flags
    checks, route = evaluate_case(verification_case, quote_grounding_ok=grounded)
    assert route == CaseRoute.REVIEW_QUEUE
    confidence_check = next(
        check for check in checks if check.code == "field_confidence_sufficient"
    )
    assert confidence_check.status == CheckStatus.FAIL


# --- Goal 3: immutable audit metadata ---


def test_audit_metadata_is_frozen_validated_and_non_blank() -> None:
    metadata = AuditMetadata(
        rules_version="kyc-rules-2.0.0",
        prompt_version="kyc-reader-live-1.1.0",
        model_version="openai/test-model",
        ocr_engine="tesseract 5.4.0",
    )
    with pytest.raises(ValidationError):
        metadata.rules_version = "mutated"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        metadata.ocr_engine = "other"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        AuditMetadata(rules_version="   ")
    with pytest.raises(ValidationError):
        AuditMetadata.model_validate({"rules_version": "v", "unexpected": "field"})
    with pytest.raises(ValidationError):
        AuditMetadata.model_validate({})


def test_build_and_resolve_audit_metadata() -> None:
    review: list[dict[str, Any]] = [
        {"metadata": {"ocr_engine": None}, "extraction": {"model_id": "", "prompt_version": ""}},
        {
            "metadata": {"ocr_engine": "tesseract 5.4.0"},
            "extraction": {
                "model_id": "openai/test-model",
                "prompt_version": "kyc-reader-live-1.1.0",
            },
        },
        {
            "metadata": {"ocr_engine": "tesseract 5.4.0"},
            "extraction": {
                "model_id": "openai/test-model",
                "prompt_version": "kyc-reader-live-1.1.0",
            },
        },
    ]
    metadata = build_audit_metadata(
        review, thresholds=PolicyThresholds(rule_version="kyc-rules-2.0.0")
    )
    assert metadata.model_dump(mode="json") == {
        "rules_version": "kyc-rules-2.0.0",
        "prompt_version": "kyc-reader-live-1.1.0",
        "model_version": "openai/test-model",
        "ocr_engine": "tesseract 5.4.0",
    }
    defaults = build_audit_metadata([])
    assert defaults.rules_version == DEFAULT_THRESHOLDS.rule_version
    assert defaults.prompt_version == "unversioned"
    assert defaults.model_version == "scripted"
    assert defaults.ocr_engine == "none"

    legacy = resolve_audit_metadata({"case_id": "legacy"})
    assert legacy == defaults
    stored = resolve_audit_metadata(
        {"case_id": "stored", "audit_metadata": metadata.model_dump(mode="json")}
    )
    assert stored == metadata


def test_repository_stamps_and_protects_audit_metadata(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    repo = SQLiteRepository(db_path)
    metadata = AuditMetadata(
        rules_version="kyc-rules-2.0.0",
        prompt_version="kyc-reader-live-1.1.0",
        model_version="openai/test-model",
        ocr_engine="tesseract 5.4.0",
    )
    repo.save_case(
        {"case_id": "audit-1", "version": 1, "status": "PENDING_REVIEW"},
        event=("maker", "case_submitted", {"route": "REVIEW_QUEUE"}),
        audit_metadata=metadata,
    )
    first = repo.list_events("audit-1")[0]
    assert first["payload"]["audit_metadata"] == metadata.model_dump(mode="json")

    # Explicit metadata is authoritative even if a payload embeds forged metadata.
    repo.append_event(
        "audit-1",
        "maker",
        "note_added",
        {"note": "x", "audit_metadata": {"rules_version": "forged"}},
        audit_metadata=metadata,
    )
    second = repo.list_events("audit-1")[1]
    assert second["payload"]["audit_metadata"] == metadata.model_dump(mode="json")

    # Omitted metadata is filled deterministically, never silently left absent.
    repo.append_event("audit-1", "maker", "defaulted", {"note": "no metadata"})
    defaulted = repo.list_events("audit-1")[2]
    assert defaulted["payload"]["audit_metadata"]["rules_version"] == DEFAULT_THRESHOLDS.rule_version
    assert defaulted["payload"]["audit_metadata"]["prompt_version"] == "unversioned"

    # Explicitly blank metadata fails closed rather than being accepted.
    with pytest.raises(ValidationError):
        repo.append_event(
            "audit-1", "maker", "blank", {"audit_metadata": {"rules_version": "   "}}
        )

    with closing(sqlite3.connect(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_events SET payload='{}' WHERE case_id='audit-1'")
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_events WHERE case_id='audit-1'")
        conn.rollback()
    assert len(repo.list_events("audit-1")) == 3


def test_api_audit_events_carry_immutable_version_metadata(
    seeded_data_dir: Path, tmp_path: Path
) -> None:
    client = TestClient(create_app(db_path=tmp_path / "api.db", data_dir=seeded_data_dir))
    maker = {"Authorization": "Bearer dev-maker-token"}
    checker = {"Authorization": "Bearer dev-checker-token"}
    expected = {
        "rules_version": DEFAULT_THRESHOLDS.rule_version,
        "prompt_version": "unversioned",
        "model_version": "scripted",
        "ocr_engine": "none",
    }

    submitted = client.post(
        "/v1/cases", headers=maker, json={"case_id": "hard-017-injection_address"}
    )
    assert submitted.status_code == 200
    assert submitted.json()["audit_metadata"] == expected
    etag = submitted.headers["etag"]

    tampered = client.post(
        "/v1/cases/hard-017-injection_address/decision",
        headers={**checker, "If-Match": etag},
        json={
            "outcome": "approve",
            "audit_metadata": {"rules_version": "forged", "model_version": "forged"},
        },
    )
    assert tampered.status_code == 422

    accepted = client.post(
        "/v1/cases/hard-017-injection_address/decision",
        headers={**checker, "If-Match": etag},
        json={"outcome": "approve", "note": "phase 2 audit test"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["audit_metadata"] == expected

    audit = client.get("/v1/cases/hard-017-injection_address/audit", headers=checker)
    assert audit.status_code == 200
    events = audit.json()
    assert [event["action"] for event in events] == ["case_submitted", "decision_recorded"]
    assert all(event["payload"]["audit_metadata"] == expected for event in events)

    db_path = tmp_path / "api.db"
    with closing(sqlite3.connect(db_path)) as conn:
        stored = conn.execute(
            "SELECT payload FROM audit_events WHERE case_id=? ORDER BY event_id",
            ("hard-017-injection_address",),
        ).fetchall()
        assert all(json.loads(row[0])["audit_metadata"] == expected for row in stored)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "DELETE FROM audit_events WHERE case_id=?",
                ("hard-017-injection_address",),
            )
        conn.rollback()


# --- Goal 4: identity matching and explainability ---


def test_compare_names_classifies_formatting_typos_transliteration_and_mismatch() -> None:
    formatting = compare_names("Erika Mustermann", "MUSTERMANN, ERIKA")
    assert formatting.matched
    assert formatting.classification == "formatting_only"
    assert not formatting.exact_raw_match
    assert formatting.similarity == 1.0
    assert formatting.normalized_a == formatting.normalized_b == "ERIKA MUSTERMANN"

    punctuation = compare_names("Erika Mustermann", "  Erika   Mustermann. ")
    assert punctuation.matched and punctuation.classification == "formatting_only"

    typo = compare_names("Erika Mustermann", "Erika Musterman")
    assert typo.matched and typo.classification == "fuzzy_match"
    assert DEFAULT_THRESHOLDS.name_match_threshold <= typo.similarity < 1.0

    transliteration = compare_names("Erika Müller", "Erika Mueller")
    assert transliteration.matched and transliteration.classification == "fuzzy_match"
    assert transliteration.similarity >= DEFAULT_THRESHOLDS.name_match_threshold

    mismatch = compare_names("Erika Mustermann", "Jordan Sample")
    assert not mismatch.matched
    assert mismatch.classification == "mismatch"
    assert mismatch.similarity < DEFAULT_THRESHOLDS.name_match_threshold

    missing = compare_names("", "Erika Mustermann")
    assert not missing.matched and missing.classification == "missing" and missing.similarity == 0.0

    strict = compare_names("Erika Mustermann", "Erika Musterman", threshold=0.99)
    assert not strict.matched and strict.classification == "mismatch"
    assert strict.threshold == 0.99
    with pytest.raises(ValueError):
        compare_names("Erika", "Erika", threshold=1.5)


def test_name_comparisons_flow_into_check_rule_ids_and_evidence_refs() -> None:
    formatted = _clean_case()
    original = formatted["fields"]["application_name"]
    parts = original.split()
    formatted["fields"]["application_name"] = (
        f"{parts[-1].upper()}, {' '.join(parts[:-1]).upper()}"
    )
    checks, route = evaluate_case(formatted)
    assert route == CaseRoute.AUTO_CLEARED
    identity = next(check for check in checks if check.code == "identity_matches_application")
    assert identity.status == CheckStatus.PASS
    assert identity.rule_id == "KYC-NAME-001"
    assert identity.evidence["classification"] == "formatting_only"
    assert {ref.field for ref in identity.evidence_refs} == {"passport_name", "application_name"}

    typo = _clean_case()
    typo_original = typo["fields"]["application_name"]
    typo["fields"]["application_name"] = typo_original[:-1]
    checks, route = evaluate_case(typo)
    assert route == CaseRoute.AUTO_CLEARED
    identity = next(check for check in checks if check.code == "identity_matches_application")
    assert identity.status == CheckStatus.PASS
    assert identity.evidence["classification"] == "fuzzy_match"

    mismatch = _clean_case()
    mismatch["fields"]["application_name"] = "Jordan Sample"
    checks, route = evaluate_case(mismatch)
    assert route == CaseRoute.REVIEW_QUEUE
    identity = next(check for check in checks if check.code == "identity_matches_application")
    assert identity.status == CheckStatus.FAIL
    assert identity.rule_id == "KYC-NAME-001"
    assert identity.evidence["classification"] == "mismatch"
    assert {ref.field for ref in identity.evidence_refs} == {"passport_name", "application_name"}
    holder = next(check for check in checks if check.code == "address_holder_matches")
    assert holder.rule_id == "KYC-POA-002"
    assert holder.evidence_refs


def test_every_check_has_rule_id_evidence_refs_and_rule_version() -> None:
    custom = PolicyThresholds(rule_version="kyc-rules-2.0.0")
    for case in build_case_pack(42):
        checks, _ = evaluate_case(case)
        for check in checks:
            assert check.rule_id.startswith("KYC-"), (case["case_id"], check.code)
            assert check.evidence_refs, (case["case_id"], check.code)
            assert check.rule_version == DEFAULT_THRESHOLDS.rule_version
        custom_checks, _ = evaluate_case(case, thresholds=custom)
        assert all(check.rule_version == "kyc-rules-2.0.0" for check in custom_checks)
