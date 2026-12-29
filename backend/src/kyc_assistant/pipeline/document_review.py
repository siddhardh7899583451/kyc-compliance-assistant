"""Connect PDF intake, scripted extraction, and quote-grounding evidence."""

import json
import os
from pathlib import Path
from typing import Any

from kyc_assistant.config.thresholds import DEFAULT_THRESHOLDS, PolicyThresholds
from kyc_assistant.llm.reader import ScriptedReader
from kyc_assistant.models.case import AuditMetadata
from kyc_assistant.models.enums import DocType
from kyc_assistant.pipeline.grounding import ground_field
from kyc_assistant.pipeline.intake import inspect_pdf


def resolve_reader():
    """Select the reader: env ``KYC_READER=live`` + ``KYC_LLM_MODEL`` opts into LiteLLM."""
    if os.getenv("KYC_READER", "scripted").strip().lower() == "live":
        from kyc_assistant.llm.reader import LiteLLMReader

        return LiteLLMReader(os.getenv("KYC_LLM_MODEL", ""))
    return ScriptedReader()


def is_live_reader(reader: Any) -> bool:
    return type(reader).__name__ == "LiteLLMReader"


def build_audit_metadata(
    document_review: list[dict[str, Any]],
    *,
    thresholds: PolicyThresholds = DEFAULT_THRESHOLDS,
) -> AuditMetadata:
    """Derive deterministic version metadata from reader/OCR provenance."""
    prompt_versions = sorted({
        str(item["extraction"]["prompt_version"]).strip()
        for item in document_review
        if item.get("extraction", {}).get("prompt_version")
    })
    model_versions = sorted({
        str(item["extraction"]["model_id"]).strip()
        for item in document_review
        if item.get("extraction", {}).get("model_id")
    })
    ocr_engines = sorted({
        str(item["metadata"]["ocr_engine"]).strip()
        for item in document_review
        if item.get("metadata", {}).get("ocr_engine")
    })
    return AuditMetadata(
        rules_version=thresholds.rule_version,
        prompt_version=", ".join(prompt_versions) or "unversioned",
        model_version=", ".join(model_versions) or "scripted",
        ocr_engine=", ".join(ocr_engines) or "none",
    )


def resolve_audit_metadata(
    case: dict[str, Any],
    *,
    thresholds: PolicyThresholds = DEFAULT_THRESHOLDS,
) -> AuditMetadata:
    """Return stored metadata for a case, or deterministically recompute it for legacy rows."""
    stored = case.get("audit_metadata")
    if isinstance(stored, dict):
        try:
            return AuditMetadata.model_validate(stored)
        except ValueError:
            pass
    return build_audit_metadata(case.get("document_review") or [], thresholds=thresholds)


def inspect_case_documents(
    case: dict[str, Any],
    data_dir: Path | str,
    *,
    reader: Any | None = None,
    enable_ocr: bool | None = None,
    thresholds: PolicyThresholds = DEFAULT_THRESHOLDS,
) -> list[dict[str, Any]]:
    root = Path(data_dir)
    active_reader = reader if reader is not None else resolve_reader()
    results = []
    seen_hashes: set[str] = set()
    for document in case["documents"]:
        path = root / document["path"]
        declared = DocType(document["doc_type"])
        meta, text = inspect_pdf(
            path, declared_type=declared, enable_ocr=enable_ocr, thresholds=thresholds
        )
        extraction = active_reader.read(meta.doc_id, meta.routed_type, text)
        grounded = [
            ground_field(
                name,
                field,
                text,
                has_text_layer=meta.has_text_layer,
                ocr_confidence=meta.ocr_confidence,
                thresholds=thresholds,
            ).model_dump(mode="json")
            for name, field in extraction.fields.items()
        ]
        results.append({
            "metadata": meta.model_dump(mode="json"),
            "extraction": extraction.model_dump(mode="json"),
            "grounded_fields": grounded,
            "duplicate": meta.sha256 in seen_hashes,
        })
        seen_hashes.add(meta.sha256)
    return results


def build_case_from_extractions(
    case: dict[str, Any], document_review: list[dict[str, Any]],
) -> tuple[dict[str, Any], bool]:
    """Build the verification input from accepted extracted values, not fixture labels."""
    extracted_fields: dict[str, Any] = {
        key: case["fields"][key]
        for key in ("pep_flag", "sanctions_near_miss", "bank_anomaly")
        if key in case["fields"]
    }
    type_to_keys = {
        DocType.APPLICATION: {"name": "application_name", "date_of_birth": "date_of_birth",
                              "address": "application_address"},
        DocType.PASSPORT: {"name": "passport_name", "date_of_birth": "passport_date_of_birth",
                           "passport_number": "passport_number", "passport_expiry": "passport_expiry",
                           "mrz1": "mrz1", "mrz2": "mrz2"},
        DocType.PROOF_OF_ADDRESS: {"name": "address_holder", "address": "address",
                                   "document_date": "address_date"},
        DocType.BANK_STATEMENT: {"iban": "iban", "bic": "bic"},
        DocType.REGISTRY_EXTRACT: {"company_status": "company_status",
                                   "is_director": "is_director", "registry_date": "registry_date"},
        DocType.SHAREHOLDER_REGISTER: {"ownership_chain": "ownership_chain"},
    }
    grounded = True
    duplicate_seen = any(item["duplicate"] for item in document_review)
    if duplicate_seen:
        extracted_fields["duplicate_document"] = True
    mislabeled_seen = any(
        DocType(item["metadata"]["declared_type"]) != DocType(item["metadata"]["routed_type"])
        for item in document_review
    )
    if mislabeled_seen:
        extracted_fields["mislabeled_document"] = True
    intake_warnings = tuple(dict.fromkeys(
        warning
        for item in document_review
        for warning in item["metadata"].get("intake_warnings", [])
    ))
    if intake_warnings:
        extracted_fields["intake_warnings"] = list(intake_warnings)
        grounded = False
    field_uncertainty_flags = tuple(dict.fromkeys(
        flag
        for item in document_review
        for entry in item.get("grounded_fields", [])
        for flag in entry.get("uncertainty_flags", [])
    ))
    if field_uncertainty_flags:
        extracted_fields["field_uncertainty_flags"] = list(field_uncertainty_flags)
        grounded = False

    for item in document_review:
        metadata = item["metadata"]
        doc_type = DocType(metadata["declared_type"])
        if (not metadata["has_text_layer"] or metadata["routed_type"] != metadata["declared_type"]
                or item["extraction"]["extraction_unknown"] or item["duplicate"]
                or metadata.get("intake_warnings")):
            grounded = False
        valid = {
            entry["field_name"]: entry
            for entry in item["grounded_fields"]
            if entry["quote_found"] and entry["value_matches_quote"]
        }
        source_fields = item["extraction"]["fields"]
        for source_name, target_name in type_to_keys.get(doc_type, {}).items():
            if source_name not in valid:
                grounded = False
                continue
            value = source_fields[source_name]["value"]
            if value is None:
                grounded = False
                continue
            if target_name == "is_director":
                extracted_fields[target_name] = value.casefold() == "true"
            elif target_name == "ownership_chain":
                try:
                    extracted_fields["ownership_chains"] = json.loads(value)
                except json.JSONDecodeError:
                    grounded = False
            else:
                extracted_fields[target_name] = value
    if "passport_date_of_birth" in extracted_fields:
        extracted_fields["passport_dob"] = extracted_fields["passport_date_of_birth"]
    if "ownership_chains" not in extracted_fields:
        extracted_fields["ownership_chains"] = []

    return ({**case, "fields": extracted_fields}, grounded)
