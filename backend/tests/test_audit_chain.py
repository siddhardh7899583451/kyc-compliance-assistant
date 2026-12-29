"""Hash-chained tamper-evident audit verification for KYC (unit + API).

Covers verify_event_chain over `audit_events`: valid chains, cross-case continuity,
tamper detection against a copied SQLite DB file with triggers dropped, plus the
GET /v1/cases/{case_id}/audit-verify endpoint and AuditMetadata preservation.
"""

import shutil
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from kyc_assistant.api.app import create_app
from kyc_assistant.db.sqlite_repo import SQLiteRepository

MAKER = {"Authorization": "Bearer dev-maker-token"}


def _client(tmp_path: Path) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "specimens"
    db_path = tmp_path / "api.db"
    app = create_app(db_path=db_path, data_dir=data_dir)
    return TestClient(app), db_path


def _seed_chain(tmp_path: Path) -> SQLiteRepository:
    repo = SQLiteRepository(tmp_path / "chain.db")
    repo.append_event("kyc-1", "analyst-maker", "case_submitted", {"route": "REVIEW_QUEUE"})
    repo.append_event("kyc-1", "reviewer-checker", "decision_recorded", {"outcome": "approve"})
    repo.append_event("kyc-2", "analyst-maker", "case_submitted", {"route": "AUTO_CLEARED"})
    return repo


def test_append_event_forms_valid_hash_chain(tmp_path: Path) -> None:
    repo = _seed_chain(tmp_path)

    report = repo.verify_event_chain("kyc-1")
    assert report["valid"] is True
    assert report["checked"] == 2
    assert report["first_broken_seq"] is None
    assert report["reason"] is None

    report_all = repo.verify_event_chain()
    assert report_all["valid"] is True
    assert report_all["checked"] == 3

    events = repo.list_events("kyc-1")
    assert events[0]["prev_hash"] is None
    assert events[1]["prev_hash"] == events[0]["event_hash"]
    assert events[0]["event_hash"] != events[1]["event_hash"]
    assert len(events[0]["event_hash"]) == 64


def test_verify_event_chain_detects_tampered_payload(tmp_path: Path) -> None:
    repo = _seed_chain(tmp_path)
    assert repo.verify_event_chain("kyc-1")["valid"] is True

    conn = sqlite3.connect(str(tmp_path / "chain.db"))
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    tampered = tmp_path / "tampered.db"
    shutil.copy2(tmp_path / "chain.db", tampered)

    tconn = sqlite3.connect(str(tampered))
    tconn.execute("DROP TRIGGER IF EXISTS audit_no_update")
    tconn.execute("DROP TRIGGER IF EXISTS audit_no_delete")
    tconn.execute("UPDATE audit_events SET payload = ? WHERE event_id = 2", ('{"outcome": "tampered"}',))
    tconn.commit()
    tconn.close()

    trepo = SQLiteRepository(tampered)
    report = trepo.verify_event_chain("kyc-1")
    assert report["valid"] is False
    assert report["checked"] == 2
    assert report["first_broken_seq"] == 2
    assert "event_hash mismatch" in report["reason"]


def test_verify_event_chain_detects_broken_prev_hash(tmp_path: Path) -> None:
    _seed_chain(tmp_path)

    conn = sqlite3.connect(str(tmp_path / "chain.db"))
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    tampered = tmp_path / "tampered.db"
    shutil.copy2(tmp_path / "chain.db", tampered)

    tconn = sqlite3.connect(str(tampered))
    tconn.execute("DROP TRIGGER IF EXISTS audit_no_update")
    tconn.execute("UPDATE audit_events SET prev_hash = '0' * 64 WHERE event_id = 2")
    tconn.commit()
    tconn.close()

    trepo = SQLiteRepository(tampered)
    report = trepo.verify_event_chain("kyc-1")
    assert report["valid"] is False
    assert report["first_broken_seq"] == 2
    assert "prev_hash chain break" in report["reason"]


def test_verify_event_chain_empty_case(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "chain.db")
    assert repo.verify_event_chain("no-such-case") == {
        "valid": True,
        "checked": 0,
        "first_broken_seq": None,
        "reason": None,
    }


def test_audit_metadata_preserved_in_event_payload(tmp_path: Path) -> None:
    repo = _seed_chain(tmp_path)
    events = repo.list_events("kyc-1")
    assert events
    payload = events[0]["payload"]
    assert "audit_metadata" in payload
    meta = payload["audit_metadata"]
    assert meta["rules_version"] and meta["prompt_version"] and meta["model_version"]


def test_audit_verify_endpoint(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    assert client.get("/v1/cases/does-not-exist/audit-verify", headers=MAKER).status_code == 404

    samples = client.get("/v1/samples", headers=MAKER).json()
    case_id = samples[0]["case_id"]
    client.post("/v1/cases", headers=MAKER, json={"case_id": case_id})

    res = client.get(f"/v1/cases/{case_id}/audit-verify", headers=MAKER)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["case_id"] == case_id
    assert set(body) == {"case_id", "valid", "checked", "first_broken_seq", "reason"}
    assert body["valid"] is True
    assert isinstance(body["checked"], int) and body["checked"] >= 1

    # Events carry hash chain fields.
    events = client.get(f"/v1/cases/{case_id}/audit", headers=MAKER).json()
    assert events and "event_hash" in events[0] and "prev_hash" in events[0]
