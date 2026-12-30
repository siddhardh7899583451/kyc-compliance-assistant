"""Phase 5 tests: portfolio analytics and tamper-evident case audit bundle export."""

from pathlib import Path

from fastapi.testclient import TestClient
from kyc_assistant.api.app import create_app

MAKER = {"Authorization": "Bearer dev-maker-token"}


def _client(tmp_path: Path) -> TestClient:
    app = create_app(db_path=tmp_path / "phase5.db", data_dir=tmp_path / "specimens")
    return TestClient(app)


def test_phase5_analytics_and_export(tmp_path: Path) -> None:
    client = _client(tmp_path)
    assert client.get("/v1/analytics").status_code == 401
    assert client.get("/v1/cases/missing/export", headers=MAKER).status_code == 404

    empty = client.get("/v1/analytics", headers=MAKER)
    assert empty.status_code == 200
    assert empty.json()["total_cases"] == 0
    assert empty.json()["audit_chain_valid"] is True

    samples = client.get("/v1/samples", headers=MAKER).json()
    corp = next((s for s in samples if s["applicant_type"] == "corporate"), samples[0])
    cid = corp["case_id"]
    assert client.post("/v1/cases", json={"case_id": cid}, headers=MAKER).status_code == 200

    analytics = client.get("/v1/analytics", headers=MAKER).json()
    assert analytics["total_cases"] == 1
    assert analytics["audit_chain_valid"] is True
    assert analytics["by_applicant_type"][corp["applicant_type"]] == 1

    export_res = client.get(f"/v1/cases/{cid}/export", headers=MAKER)
    assert export_res.status_code == 200
    body = export_res.json()
    assert body["case_id"] == cid
    assert body["audit_verify"]["valid"] is True
    assert body["kyb_summary"]["case_id"] == cid
    assert body["evidence"]["case_id"] == cid
    assert len(body["audit_events"]) >= 1
