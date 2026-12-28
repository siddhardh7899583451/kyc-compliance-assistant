"""Plumbing tests for the live-eval harness, OCR-safe intake and OCR grounding mode."""

from pathlib import Path

from kyc_assistant.eval.live_eval import evaluate_live, render_live_report
from kyc_assistant.fixtures.pdf_builder import render_specimen_pdf
from kyc_assistant.llm.reader import LiteLLMReader, ScriptedReader, _repair_mrz_fields
from kyc_assistant.models.enums import DocType, GroundingMode
from kyc_assistant.models.extraction import DocumentExtraction, ExtractedField
from kyc_assistant.paths import DATA_DIR
from kyc_assistant.pipeline.grounding import ground_field
from kyc_assistant.pipeline.intake import inspect_pdf


def _mrz_extraction(mrz1: str, mrz2: str) -> DocumentExtraction:
    return DocumentExtraction(
        doc_id="doc-1",
        doc_type=DocType.PASSPORT,
        fields={
            "name": ExtractedField(value="Erika Mustermann", quote="Name: Erika Mustermann"),
            "mrz1": ExtractedField(value=mrz1, quote=f"MRZ1: {mrz1}"),
            "mrz2": ExtractedField(value=mrz2, quote=f"MRZ2: {mrz2}"),
        },
    )


def test_mrz_repair_copies_exact_document_line_once_model_identifies_it() -> None:
    real1 = "P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<"
    real2 = "XA42587D<0GBR9005145F3104127<<<<<<<<<<<<<<00"
    text = "\n".join([
        "SPECIMEN passport", "Name: Erika Mustermann", "Date of birth: 1990-05-14",
        f"MRZ1: {real1}", f"MRZ2: {real2}",
    ])
    # small model miscounts '<' filler runs
    broken = _mrz_extraction("<P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<", "<XA42587D<0GBR9005145F3104127<<<<<<<<<<<<<<00")
    repaired = _repair_mrz_fields(broken, text)
    assert repaired.fields["mrz1"].value == real1
    assert repaired.fields["mrz1"].quote == f"MRZ1: {real1}"
    assert repaired.fields["mrz2"].value == real2
    # non-MRZ fields and other doc types are never rewritten
    assert repaired.fields["name"] == broken.fields["name"]
    other = DocumentExtraction(doc_id="d", doc_type=DocType.APPLICATION, fields=broken.fields)
    assert _repair_mrz_fields(other, text) is other


def test_live_eval_entrypoint_requires_a_model_or_reader() -> None:
    try:
        evaluate_live(DATA_DIR / "specimens", model="", limit=1)
    except ValueError as exc:
        assert "KYC_LLM_MODEL" in str(exc) or "model" in str(exc).lower()
    else:  # pragma: no cover - environment may define KYC_LLM_MODEL
        raise AssertionError("evaluate_live should refuse to run without a model or explicit reader")
    assert LiteLLMReader is not None


def test_live_eval_plumbing_and_report_with_deterministic_reader() -> None:
    result = evaluate_live(
        DATA_DIR / "specimens", limit=1, reader=ScriptedReader(), enable_ocr=False,
    )
    assert result["partial"] is True and result["gates_passed"] is False
    assert result["cases_run"] == 1
    assert result["decision_accuracy"] == 1.0
    assert result["false_auto_approvals"] == []
    assert result["field_accuracy"]["text_layer"]["accuracy"] == 1.0
    assert result["grounding"]["grounding_rate"] == 1.0
    assert result["documents"]["extraction_unknown"] == 0
    report = render_live_report(result)
    assert "PARTIAL RUN" in report and "Text-layer field normalized accuracy" in report
    assert any(g["name"] == "Full benchmark (not partial)" and not g["passed"] for g in result["gates"])


def test_image_only_pdf_without_ocr_stays_image_only_and_ungroundable(tmp_path: Path) -> None:
    out = tmp_path / "scan.pdf"
    render_specimen_pdf(
        out, "Specimen passport", ["Name: Erika Mustermann", "Passport number: XA42587D"], image_only=True,
    )
    meta, text = inspect_pdf(out, declared_type=DocType.PASSPORT, enable_ocr=False)
    assert meta.has_text_layer is False
    assert meta.text_source == "none"
    assert meta.ocr_applied is False
    assert text == ""
    grounded = ground_field(
        "name", ExtractedField(value="Erika Mustermann", quote="Name: Erika Mustermann"), text,
        has_text_layer=False,
    )
    assert grounded.grounding_mode == GroundingMode.OCR_FUZZY
    assert grounded.quote_found is False and grounded.value_matches_quote is False


class _TamperingReader:
    """Wrap ScriptedReader and corrupt the application name to force a field miss."""

    def __init__(self, inner):
        self.inner = inner

    def read(self, doc_id, doc_type, text):
        extraction = self.inner.read(doc_id, doc_type, text)
        if doc_type == DocType.APPLICATION and "name" in extraction.fields:
            fields = dict(extraction.fields)
            fields["name"] = fields["name"].model_copy(update={"value": "Wrong Name"})
            extraction = extraction.model_copy(update={"fields": fields})
        return extraction


def test_live_eval_collects_and_renders_field_misses() -> None:
    from kyc_assistant.llm.reader import ScriptedReader

    result = evaluate_live(
        DATA_DIR / "specimens", limit=1,
        reader=_TamperingReader(ScriptedReader()), enable_ocr=False,
    )
    misses = result["field_accuracy"]["overall"]["misses"]
    assert misses == [{
        "case_id": "clean-ind-001", "doc_type": "application", "field": "application_name",
        "expected": "Erika Mustermann", "actual": "Wrong Name",
    }]
    report = render_live_report(result)
    assert "## Field misses (error analysis)" in report
    assert "clean-ind-001 / application / application_name: expected 'Erika Mustermann', got 'Wrong Name'" in report

