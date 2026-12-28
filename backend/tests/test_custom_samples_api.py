"""Tests for P1 custom synthetic KYC sample API + scenario pipeline."""


from fastapi.testclient import TestClient
from kyc_assistant.api.app import create_app
from kyc_assistant.fixtures.custom_samples import (
    SCENARIOS,
    KycSampleInput,
    build_custom_kyc_case,
)
from kyc_assistant.pipeline.case_engine import evaluate_case
from kyc_assistant.pipeline.document_review import build_case_from_extractions, inspect_case_documents


def _make_client(tmp_path, role="maker"):
    data_dir = tmp_path / "specimens"
    client = TestClient(create_app(db_path=tmp_path / "api.db", data_dir=data_dir))
    token = "dev-maker-token" if role == "maker" else "dev-checker-token"
    client.headers = {**client.headers, "Authorization": f"Bearer {token}"}
    return client


def _spec(**overrides):
    base = KycSampleInput()
    data = base.model_dump(mode="json")
    data.update(overrides)
    return KycSampleInput(**data)


def test_all_scenarios_produce_declared_route_through_real_pipeline(tmp_path):
    """Every scenario renders PDFs and routes through inspect → build → evaluate as declared."""
    data_root = tmp_path / "specimens"
    from kyc_assistant.fixtures.custom_samples import CORPORATE_SCENARIOS
    for scenario, meta in SCENARIOS.items():
        app_type = "corporate" if scenario in CORPORATE_SCENARIOS else "individual"
        spec = _spec(scenario=scenario, applicant_type=app_type, case_id=f"custom-kyc-{scenario.replace('_', '-')}")
        rendered = build_custom_kyc_case(spec, case_id=spec.case_id, data_root=data_root)
        assert rendered["case_id"] == spec.case_id
        assert rendered["expected_route"] == meta["route"]
        assert rendered["applicant_type"] == spec.applicant_type
        reviewed = inspect_case_documents(rendered, data_root)
        verification_case, grounded = build_case_from_extractions(rendered, reviewed)
        checks, route = evaluate_case(verification_case, quote_grounding_ok=grounded)
        assert route.value == meta["route"], f"{scenario}: expected {meta['route']}, got {route.value}"
        if scenario == "clean":
            assert route.value == "AUTO_CLEARED"
        if scenario in {"injection_address", "injection_application"}:
            assert route.value != "AUTO_CLEARED"


def test_clean_scenario_auto_cleared(tmp_path):
    data_root = tmp_path / "specimens"
    spec = _spec(scenario="clean", case_id="custom-kyc-clean")
    rendered = build_custom_kyc_case(spec, case_id=spec.case_id, data_root=data_root)
    reviewed = inspect_case_documents(rendered, data_root)
    verification_case, grounded = build_case_from_extractions(rendered, reviewed)
    checks, route = evaluate_case(verification_case, quote_grounding_ok=grounded)
    assert route.value == "AUTO_CLEARED"


def test_api_create_list_get_update_delete_custom_sample(tmp_path):
    client = _make_client(tmp_path, "maker")
    data_root = tmp_path / "specimens"
    spec = {
        "applicant_type": "individual",
        "scenario": "clean",
        "label": "My clean custom case",
        "name": "Alex Morgan",
        "date_of_birth": "1990-05-14",
        "passport_expiry": "2031-04-12",
        "address": "12 Example Road, London SW1A 1AA",
        "address_date": "2026-09-01",
        "iban": "GB82WEST12345698765432",
        "bic": "WESTGB2L",
        "company_status": "ACTIVE",
        "is_director": True,
        "ownership_chain": "60,70",
        "registry_date": "2026-10-01",
    }

    # create
    r = client.post("/v1/custom-samples", json={"spec": spec})
    assert r.status_code == 200, r.text
    body = r.json()
    case_id = body["case_id"]
    assert case_id.startswith("custom-kyc-")
    assert body["is_custom"] is True
    assert body["rendered"]["expected_route"] == "AUTO_CLEARED"
    assert "created_at" in body and "updated_at" in body
    assert (data_root / "custom" / case_id).is_dir()

    # list
    r = client.get("/v1/custom-samples")
    assert r.status_code == 200
    assert any(s["case_id"] == case_id for s in r.json())

    # get
    r = client.get(f"/v1/custom-samples/{case_id}")
    assert r.status_code == 200
    assert r.json()["case_id"] == case_id
    assert r.json()["spec"]["name"] == "Alex Morgan"

    # update (change name)
    spec["name"] = "Updated Name"
    r = client.put(f"/v1/custom-samples/{case_id}", json={"spec": spec})
    assert r.status_code == 200, r.text
    assert r.json()["spec"]["name"] == "Updated Name"
    assert r.json()["updated_at"] >= r.json()["created_at"]

    # delete
    r = client.delete(f"/v1/custom-samples/{case_id}")
    assert r.status_code == 200
    r = client.get(f"/v1/custom-samples/{case_id}")
    assert r.status_code == 404


def test_api_validation_errors_and_conflicts(tmp_path):
    client = _make_client(tmp_path, "maker")
    good_spec = {
        "applicant_type": "individual", "scenario": "clean", "label": "", "name": "Alex Morgan",
        "date_of_birth": "1990-05-14", "passport_expiry": "2031-04-12",
        "address": "12 Example Road, London SW1A 1AA", "address_date": "2026-09-01",
        "iban": "GB82WEST12345698765432", "bic": "WESTGB2L", "company_status": "ACTIVE",
        "is_director": True, "ownership_chain": "60,70", "registry_date": "2026-10-01",
    }

    # bad case_id pattern
    r = client.post("/v1/custom-samples", json={"spec": {**good_spec, "case_id": "bad-id!"}})
    assert r.status_code == 422, r.text

    # duplicate id
    r1 = client.post("/v1/custom-samples", json={"spec": {**good_spec, "case_id": "custom-kyc-dup"}})
    assert r1.status_code == 200
    r2 = client.post("/v1/custom-samples", json={"spec": {**good_spec, "case_id": "custom-kyc-dup"}})
    assert r2.status_code == 409, r2.text

    # unknown get/update/delete
    r = client.get("/v1/custom-samples/custom-kyc-nope")
    assert r.status_code == 404
    r = client.put("/v1/custom-samples/custom-kyc-nope", json={"spec": good_spec})
    assert r.status_code == 404
    r = client.delete("/v1/custom-samples/custom-kyc-nope")
    assert r.status_code == 404

    # corporate scenario with individual type -> 422
    r = client.post("/v1/custom-samples", json={"spec": {**good_spec, "applicant_type": "individual", "scenario": "dissolved_company"}})
    assert r.status_code == 422, r.text


def test_api_role_enforcement(tmp_path):
    maker = _make_client(tmp_path, "maker")
    checker = _make_client(tmp_path, "checker")
    good_spec = {
        "applicant_type": "individual", "scenario": "clean", "label": "", "name": "Alex Morgan",
        "date_of_birth": "1990-05-14", "passport_expiry": "2031-04-12",
        "address": "12 Example Road, London SW1A 1AA", "address_date": "2026-09-01",
        "iban": "GB82WEST12345698765432", "bic": "WESTGB2L", "company_status": "ACTIVE",
        "is_director": True, "ownership_chain": "60,70", "registry_date": "2026-10-01",
    }
    # checker cannot create
    r = checker.post("/v1/custom-samples", json={"spec": good_spec})
    assert r.status_code == 403, r.text

    # create as maker, then checker cannot update/delete/generate
    r = maker.post("/v1/custom-samples", json={"spec": {**good_spec, "case_id": "custom-kyc-role-check"}})
    assert r.status_code == 200, r.text
    cid = r.json()["case_id"]
    r = checker.put(f"/v1/custom-samples/{cid}", json={"spec": good_spec})
    assert r.status_code == 403, r.text
    r = checker.delete(f"/v1/custom-samples/{cid}")
    assert r.status_code == 403, r.text
    r = checker.post("/v1/samples/generate", json={"seed": 42})
    assert r.status_code == 403, r.text
    r = maker.post("/v1/samples/generate", json={"seed": 42})
    assert r.status_code == 200, r.text


def test_submit_custom_case_maker_then_checker_decision(tmp_path):
    client = _make_client(tmp_path, "maker")
    good_spec = {
        "applicant_type": "individual", "scenario": "clean", "label": "", "name": "Alex Morgan",
        "date_of_birth": "1990-05-14", "passport_expiry": "2031-04-12",
        "address": "12 Example Road, London SW1A 1AA", "address_date": "2026-09-01",
        "iban": "GB82WEST12345698765432", "bic": "WESTGB2L", "company_status": "ACTIVE",
        "is_director": True, "ownership_chain": "60,70", "registry_date": "2026-10-01",
    }
    r = client.post("/v1/custom-samples", json={"spec": {**good_spec, "case_id": "custom-kyc-submit-me"}})
    assert r.status_code == 200
    case_id = r.json()["case_id"]

    # submit as maker
    r = client.post("/v1/cases", json={"case_id": case_id})
    assert r.status_code == 200, r.text
    assert r.json()["route"] == "AUTO_CLEARED"
    assert "etag" in r.headers

    # appears in review queue only if pending; auto-cleared skips review -> use review route instead
    # recreate with a review-queue scenario
    r2 = client.post("/v1/custom-samples", json={"spec": {**good_spec, "scenario": "name_mismatch", "case_id": "custom-kyc-review-me"}})
    assert r2.status_code == 200
    case_id2 = r2.json()["case_id"]
    r3 = client.post("/v1/cases", json={"case_id": case_id2})
    assert r3.status_code == 200
    assert r3.json()["route"] == "REVIEW_QUEUE"
    etag2 = r3.headers["etag"]

    # checker cannot submit (403)
    checker = _make_client(tmp_path, "checker")
    r = checker.post("/v1/cases", json={"case_id": case_id2})
    assert r.status_code == 403

    # stale etag 412
    r = checker.post(
        f"/v1/cases/{case_id2}/decision",
        headers={"If-Match": '"0"'},
        json={"outcome": "approve"},
    )
    assert r.status_code == 412

    # valid decision
    r = checker.post(
        f"/v1/cases/{case_id2}/decision",
        headers={"If-Match": etag2},
        json={"outcome": "approve", "note": "ok test@example.com"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "APPROVED"
    assert r.json()["decision"]["note"] == "ok [REDACTED_EMAIL]"

    # audit
    r = checker.get(f"/v1/cases/{case_id2}/audit")
    assert r.status_code == 200


def test_edit_after_submit_blocked(tmp_path):
    client = _make_client(tmp_path, "maker")
    good_spec = {
        "applicant_type": "individual", "scenario": "clean", "label": "", "name": "Alex Morgan",
        "date_of_birth": "1990-05-14", "passport_expiry": "2031-04-12",
        "address": "12 Example Road, London SW1A 1AA", "address_date": "2026-09-01",
        "iban": "GB82WEST12345698765432", "bic": "WESTGB2L", "company_status": "ACTIVE",
        "is_director": True, "ownership_chain": "60,70", "registry_date": "2026-10-01",
    }
    r = client.post("/v1/custom-samples", json={"spec": {**good_spec, "case_id": "custom-kyc-edit-block"}})
    assert r.status_code == 200
    case_id = r.json()["case_id"]
    client.post("/v1/cases", json={"case_id": case_id})  # submit -> marks submitted
    r = client.put(f"/v1/custom-samples/{case_id}", json={"spec": good_spec})
    assert r.status_code == 409, r.text


def test_list_cases_and_generate_pack_endpoint(tmp_path):
    client = _make_client(tmp_path, "maker")
    good_spec = {
        "applicant_type": "individual", "scenario": "clean", "label": "", "name": "Alex Morgan",
        "date_of_birth": "1990-05-14", "passport_expiry": "2031-04-12",
        "address": "12 Example Road, London SW1A 1AA", "address_date": "2026-09-01",
        "iban": "GB82WEST12345698765432", "bic": "WESTGB2L", "company_status": "ACTIVE",
        "is_director": True, "ownership_chain": "60,70", "registry_date": "2026-10-01",
    }
    # Submitted-cases listing used by the frontend queue.
    r = client.get("/v1/cases")
    assert r.status_code == 200
    assert r.json() == []
    r = client.post("/v1/custom-samples", json={"spec": {**good_spec, "case_id": "custom-kyc-gen-keep"}})
    assert r.status_code == 200
    r = client.post("/v1/cases", json={"case_id": "custom-kyc-gen-keep"})
    assert r.status_code == 200
    r = client.get("/v1/cases")
    assert r.status_code == 200
    assert [c["case_id"] for c in r.json()] == ["custom-kyc-gen-keep"]

    # Regenerate the seeded pack (explicit maker action); custom samples survive.
    data_root = tmp_path / "specimens"
    before = (data_root / "cases.json").read_text(encoding="utf-8")
    r = client.post("/v1/samples/generate", json={"seed": 42})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["seed"] == 42
    assert body["total_cases"] == 60
    assert body["auto_cleared"] == 21
    assert body["route_counts"]["AUTO_CLEARED"] == 21
    assert sum(body["route_counts"].values()) == 60
    assert sum(v for k, v in body["route_counts"].items() if k != "AUTO_CLEARED") == 39
    assert (data_root / "cases.json").read_text(encoding="utf-8") == before
    assert (data_root / "custom" / "custom-kyc-gen-keep").is_dir()
    samples = client.get("/v1/samples").json()
    assert len([s for s in samples if not s.get("is_custom")]) == 60
    assert any(s["case_id"] == "custom-kyc-gen-keep" and s["is_custom"] for s in samples)

    # An explicit non-default seed is honoured by the API.
    r = client.post("/v1/samples/generate", json={"seed": 7})
    assert r.status_code == 200, r.text
    assert r.json()["seed"] == 7
    assert r.json()["total_cases"] == 60
    r = client.post("/v1/samples/generate", json={"seed": "not-an-int"})
    assert r.status_code == 422


def _js_exports(text: str) -> set[str]:
    import re
    names: set[str] = set()
    for m in re.finditer(r"export\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z_$][\w$]*)", text):
        names.add(m.group(1))
    for m in re.finditer(r"export\s*\{([^}]*)\}", text):
        for part in m.group(1).split(","):
            part = part.strip()
            if not part:
                continue
            names.add(part.split(" as ")[-1].strip())
    return names


def test_frontend_js_imports_resolve_and_old_static_removed():
    """Catch module export mismatches that would break the zero-build ES-module frontend."""
    import re

    from kyc_assistant.paths import BACKEND_DIR, FRONTEND_DIR

    js_dir = FRONTEND_DIR / "js"
    files = {p.name: p.read_text(encoding="utf-8") for p in js_dir.glob("*.js")}
    assert files, "frontend/js modules missing"
    exports = {name: _js_exports(text) for name, text in files.items()}
    for name, text in files.items():
        for m in re.finditer(r'import\s*\{([^}]*)\}\s*from\s*["\']\./([\w.-]+\.js)["\']', text):
            target = m.group(2)
            assert target in exports, f"{name} imports missing module {target}"
            for part in m.group(1).split(","):
                part = part.strip()
                if not part:
                    continue
                imported = part.split(" as ")[0].strip()
                assert imported in exports[target], f"{name} imports '{imported}' which {target} does not export"
    assert not (BACKEND_DIR / "src" / "kyc_assistant" / "api" / "static" / "index.html").exists()


def test_frontend_served_and_assets_load(tmp_path):
    client = TestClient(create_app(db_path=tmp_path / "api.db"))
    r = client.get("/")
    assert r.status_code == 200
    text = r.text
    assert "frontend" in text.lower() or "KYC" in text
    # old static path no longer referenced
    assert "api/static" not in text
    r = client.get("/assets/css/styles.css")
    assert r.status_code == 200
    r = client.get("/assets/js/main.js")
    assert r.status_code == 200


def test_benchmark_pack_untouched_by_custom_ops(tmp_path):
    data_dir = tmp_path / "specimens"
    client = TestClient(create_app(db_path=tmp_path / "api.db", data_dir=data_dir))
    client.headers = {**client.headers, "Authorization": "Bearer dev-maker-token"}
    # create a custom sample
    good_spec = {
        "applicant_type": "individual", "scenario": "clean", "label": "", "name": "Alex Morgan",
        "date_of_birth": "1990-05-14", "passport_expiry": "2031-04-12",
        "address": "12 Example Road, London SW1A 1AA", "address_date": "2026-09-01",
        "iban": "GB82WEST12345698765432", "bic": "WESTGB2L", "company_status": "ACTIVE",
        "is_director": True, "ownership_chain": "60,70", "registry_date": "2026-10-01",
    }
    r = client.post("/v1/custom-samples", json={"spec": good_spec})
    assert r.status_code == 200
    # samples list still has 60 base + 1 custom; base routes unchanged
    r = client.get("/v1/samples")
    assert r.status_code == 200
    samples = r.json()
    base = [s for s in samples if not s.get("is_custom")]
    custom = [s for s in samples if s.get("is_custom")]
    assert len(base) == 60
    assert len(custom) == 1
    assert sum(s["expected_route"] == "AUTO_CLEARED" for s in base) == 21
