"""Phase 4 tests: quote-span evidence locator, /evidence, and /kyb-summary endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient
from kyc_assistant.api.app import create_app
from kyc_assistant.pipeline.grounding import locate_quote_span

MAKER = {"Authorization": "Bearer dev-maker-token"}


def _client(tmp_path: Path) -> TestClient:
    app = create_app(db_path=tmp_path / "phase4.db", data_dir=tmp_path / "specimens")
    return TestClient(app)


def test_locate_quote_span_exact_and_context() -> None:
    doc = "Line one\nApplicant Name: Priya Nair\nCountry: IN\n"
    span = locate_quote_span("Applicant Name: Priya Nair", doc, context_chars=10)
    assert span is not None
    assert span["match_mode"] == "exact"
    assert span["line_number"] == 2
    assert span["snippet_match"] == "Applicant Name: Priya Nair"
    assert "Line one" in str(span["snippet_before"])


def test_locate_quote_span_wrapped_and_normalized() -> None:
    doc = "Legal   Name:\nAcme  Exports   Pvt Ltd"
    span = locate_quote_span('"Legal Name: Acme Exports Pvt Ltd"', doc)
    assert span is not None
    assert span["match_mode"] == "normalized"
    assert "acme exports pvt ltd" in str(span["snippet_match"]).lower()


def test_locate_quote_span_missing() -> None:
    assert locate_quote_span("not present anywhere", "some document text") is None
    assert locate_quote_span(None, "some document text") is None
    assert locate_quote_span("abc", "") is None


def test_evidence_and_kyb_summary_endpoints(tmp_path: Path) -> None:
    client = _client(tmp_path)
    assert client.get("/v1/cases/missing/evidence", headers=MAKER).status_code == 404
    assert client.get("/v1/cases/missing/kyb-summary", headers=MAKER).status_code == 404

    samples = client.get("/v1/samples", headers=MAKER).json()
    assert samples
    corp = next((s for s in samples if s["applicant_type"] == "corporate"), samples[0])
    case_id = corp["case_id"]

    sub = client.post("/v1/cases", json={"case_id": case_id}, headers=MAKER)
    assert sub.status_code == 200

    ev = client.get(f"/v1/cases/{case_id}/evidence", headers=MAKER)
    assert ev.status_code == 200
    ev_body = ev.json()
    assert ev_body["case_id"] == case_id
    assert len(ev_body["documents"]) >= 1
    first_doc = ev_body["documents"][0]
    assert "fields" in first_doc

    kyb = client.get(f"/v1/cases/{case_id}/kyb-summary", headers=MAKER)
    assert kyb.status_code == 200
    kyb_body = kyb.json()
    assert kyb_body["case_id"] == case_id
    assert kyb_body["is_corporate"] == (corp["applicant_type"] == "corporate")
    assert "check_counts" in kyb_body
    assert "kyb_checks" in kyb_body
    assert "attention_checks" in kyb_body
