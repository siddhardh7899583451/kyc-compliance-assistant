"""FastAPI service for KYC intake, policy questions, decisions, and audit."""

import json
import re
from datetime import UTC
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from kyc_assistant.api.auth import Actor, get_actor, validate_runtime_auth_config
from kyc_assistant.db.sample_repo import CustomSampleRepository
from kyc_assistant.db.sqlite_repo import SQLiteRepository, VersionConflictError
from kyc_assistant.fixtures.custom_samples import CORPORATE_SCENARIOS, SCENARIOS, KycSampleInput, build_custom_kyc_case
from kyc_assistant.fixtures.generator import generate_dataset
from kyc_assistant.models.enums import CaseRoute
from kyc_assistant.paths import DATA_DIR, FRONTEND_DIR, PROJECT_ROOT
from kyc_assistant.pipeline.case_engine import evaluate_case
from kyc_assistant.pipeline.document_review import (
    build_audit_metadata,
    build_case_from_extractions,
    inspect_case_documents,
    is_live_reader,
    resolve_audit_metadata,
    resolve_reader,
)
from kyc_assistant.pipeline.ocr import ocr_available
from kyc_assistant.rag.assistant import PolicyAssistant
from pydantic import BaseModel, ConfigDict


class CaseSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["approve", "reject", "request_info"]
    note: str = ""


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str


class CustomSampleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spec: KycSampleInput
    case_id: str | None = None


class CustomSampleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spec: KycSampleInput


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed: int = 42


_CUSTOM_ID_RE = re.compile(r"^custom-kyc-[a-z0-9-]{3,32}$")


def _redact(text: str) -> str:
    text = re.sub(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", "[REDACTED_IBAN]", text, flags=re.I)
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[REDACTED_EMAIL]", text)
    text = re.sub(r"\b(?:\+?\d[\d -]{8,}\d)\b", "[REDACTED_PHONE]", text)
    return text[:500]


def _iso_now() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat()


APP_VERSION = "2.0.0"

# Human-first recovery guidance layered on top of the technical ``detail`` field.
# The original detail is always preserved for API consumers and tests.
_ERROR_GUIDANCE: dict[int, tuple[str, str]] = {
    400: ("The request could not be understood.", "Check the highlighted fields and try again."),
    401: ("Please sign in to continue.", "Use the role switch in the top bar, then retry."),
    403: ("Your current role cannot perform this action.", "Switch to the required role in the top bar, then retry."),
    404: ("That item could not be found.", "Refresh the list and try again."),
    409: ("This item changed or is not ready for that action.", "Reload it to see the latest state, then try again."),
    412: ("This case was updated by someone else while you had it open.", "Click Reload to load the latest version, then try again."),
    413: ("That file or payload is too large.", "Remove large files or shorten the content, then retry."),
    422: ("Some details need attention before this can be saved.", "Fix the highlighted fields and try again."),
    429: ("Too many attempts in a short period.", "Wait a few seconds, then retry."),
    500: ("The local server hit an unexpected problem.", "Check the minimized server window for details, then retry."),
}


def _guidance_for(status_code: int, detail: object = "") -> tuple[str, str]:
    user_message, action = _ERROR_GUIDANCE.get(
        status_code, ("Something did not work as expected.", "Please try again.")
    )
    text = str(detail or "").lower()
    if status_code == 403:
        if "checker" in text:
            action = "Switch to Checker role in the top bar, then retry."
        elif "maker" in text:
            action = "Switch to Maker role in the top bar, then retry."
    if status_code in (409, 412) and any(w in text for w in ("version", "etag", "changed", "updated", "stale")):
        action = "Click Reload to load the latest version, then try again."
    return user_message, action


def _field_errors(exc: RequestValidationError) -> list[dict[str, str]]:
    field_errors: list[dict[str, str]] = []
    try:
        for err in exc.errors():
            loc = err.get("loc") or ()
            field = ".".join(str(part) for part in loc if part not in ("body", "query", "path")) or "form"
            field_errors.append({"field": field, "message": str(err.get("msg", "Invalid value"))})
    except Exception:
        return []
    return field_errors


def _generate_case_id(existing: set[str], desired: str | None) -> str:
    if desired:
        if not _CUSTOM_ID_RE.fullmatch(desired):
            raise HTTPException(
                status_code=422,
                detail="Custom KYC sample IDs must match '^custom-kyc-[a-z0-9-]{3,32}$'",
            )
        if desired in existing:
            raise HTTPException(status_code=409, detail=f"Custom sample '{desired}' already exists")
        return desired
    import hashlib

    suffix = hashlib.sha256(_iso_now().encode("utf-8")).hexdigest()[:8]
    candidate = f"custom-kyc-{suffix}"
    while candidate in existing:
        suffix = hashlib.sha256((_iso_now() + suffix).encode("utf-8")).hexdigest()[:8]
        candidate = f"custom-kyc-{suffix}"
    return candidate


def create_app(
    *,
    db_path: Path | str | None = None,
    data_dir: Path | str | None = None,
    frontend_dir: Path | str | None = None,
    reader=None,
) -> FastAPI:
    validate_runtime_auth_config()
    if db_path is None:
        db_path = DATA_DIR / "kyc_assistant.db"
    if data_dir is None:
        data_dir = DATA_DIR / "specimens"
    if frontend_dir is None:
        frontend_dir = FRONTEND_DIR

    active_reader = reader if reader is not None else resolve_reader()
    data_root = Path(data_dir)
    cases_path = data_root / "cases.json"
    if not cases_path.exists():
        generate_dataset(data_root, seed=42)
    source_cases = json.loads(cases_path.read_text(encoding="utf-8"))
    cases_by_id = {case["case_id"]: case for case in source_cases}
    repo = SQLiteRepository(db_path)
    custom_repo = CustomSampleRepository(db_path)
    rag = PolicyAssistant()
    app = FastAPI(title="KYC & Compliance Document Assistant", version=APP_VERSION)

    # The static Demo Hub is opened from file:// and polls /health cross-origin.
    # The service binds to 127.0.0.1 and uses local dev bearer tokens; production
    # deployments must restrict origins via a reverse proxy / environment policy.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    import logging
    import os
    import time
    from collections import defaultdict, deque

    _logger = logging.getLogger("kyc_assistant.api")
    _max_payload_bytes = 1_048_576  # 1 MiB safety limit
    _rate_limit = int(os.getenv("KYC_RATE_LIMIT_PER_MIN", "0") or "0")
    _hits: dict[str, deque[float]] = defaultdict(deque)
    _last_prune = [0.0]

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        import uuid

        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        start = time.perf_counter()
        if request.url.path.startswith("/v1/"):
            content_length = request.headers.get("content-length")
            if content_length and content_length.isdigit() and int(content_length) > _max_payload_bytes:
                return JSONResponse(
                    status_code=413,
                    content={
                        "type": "about:blank",
                        "title": "Payload Too Large",
                        "status": 413,
                        "detail": f"Request payload exceeds {_max_payload_bytes} bytes",
                    },
                    headers={"X-Request-ID": request_id},
                    media_type="application/problem+json",
                )
        if _rate_limit > 0 and request.url.path.startswith("/v1/"):
            now = time.monotonic()
            if now - _last_prune[0] > 60.0 or len(_hits) > 1024:
                stale = [ip for ip, q in _hits.items() if not q or now - q[-1] > 60.0]
                for ip in stale:
                    _hits.pop(ip, None)
                _last_prune[0] = now
            client_ip = request.client.host if request.client else "unknown"
            bucket = _hits[client_ip]
            while bucket and now - bucket[0] > 60.0:
                bucket.popleft()
            if len(bucket) >= _rate_limit:
                return JSONResponse(
                    status_code=429,
                    content={
                        "type": "about:blank",
                        "title": "Too Many Requests",
                        "status": 429,
                        "detail": "Rate limit exceeded",
                    },
                    headers={"Retry-After": "60", "X-Request-ID": request_id},
                    media_type="application/problem+json",
                )
            bucket.append(now)

        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers.setdefault("X-Request-ID", request_id)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith("/v1/"):
            response.headers.setdefault("Cache-Control", "no-store")
            _logger.info(
                json.dumps(
                    {
                        "event": "http_request",
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                        "duration_ms": duration_ms,
                    }
                )
            )
        return response

    @app.exception_handler(HTTPException)
    async def problem_http_handler(_: Request, exc: HTTPException) -> JSONResponse:
        user_message, suggested_action = _guidance_for(exc.status_code, exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"type": "about:blank", "title": "Request failed", "status": exc.status_code,
                     "detail": exc.detail,
                     "user_message": user_message,
                     "suggested_action": suggested_action},
            media_type="application/problem+json",
        )

    @app.exception_handler(RequestValidationError)
    async def problem_validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        field_errors = _field_errors(exc)
        if field_errors:
            user_message = "Please correct: " + "; ".join(
                f"{fe['field']} ({fe['message']})" for fe in field_errors[:3]
            )
        else:
            user_message = "Some submitted fields were not valid."
        return JSONResponse(
            status_code=422,
            content={"type": "about:blank", "title": "Invalid request", "status": 422,
                     "detail": str(exc.errors()),
                     "user_message": user_message,
                     "suggested_action": "Fix the highlighted fields and try again.",
                     "field_errors": field_errors},
            media_type="application/problem+json",
        )

    # --- static serving ---
    frontend_dir = Path(frontend_dir)
    index_path = frontend_dir / "index.html"
    if index_path.exists():
        @app.get("/", response_class=HTMLResponse)
        def console() -> HTMLResponse:
            return HTMLResponse(index_path.read_text(encoding="utf-8"))

        assets_dir = frontend_dir
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
    else:
        @app.get("/", response_class=HTMLResponse)
        def console() -> HTMLResponse:
            return HTMLResponse(
                "<html><body><h2>Frontend not found</h2>"
                "<p>Build or extract the <code>frontend/</code> directory at the project root.</p>"
                "<a href='/docs'>API Docs</a></body></html>"
            )

    # --- Shared Demo Hub (read-only) + workflow doc ---------------------
    demo_dir = PROJECT_ROOT.parent / "demo"
    if demo_dir.is_dir():
        app.mount("/hub", StaticFiles(directory=str(demo_dir), html=True), name="demo-hub")

    @app.get("/workflows", response_class=HTMLResponse, include_in_schema=False)
    def workflows_doc() -> HTMLResponse:
        import html as _html

        md_path = PROJECT_ROOT.parent / "PROJECT_WORKFLOWS.md"
        try:
            body = md_path.read_text(encoding="utf-8")
        except OSError:
            body = "Workflow document not found."
        return HTMLResponse(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Workflow diagrams · KYC Case Desk</title>"
            "<style>body{font:15px/1.6 Segoe UI,system-ui,sans-serif;max-width:920px;margin:0 auto;"
            "padding:32px 20px;color:#142a35}pre{white-space:pre-wrap;word-break:break-word;"
            "background:#f5f9fa;border:1px solid #d5e0e3;border-radius:12px;padding:18px}"
            "a{color:#126e70;font-weight:700}.bar{margin-bottom:16px}</style></head><body>"
            "<div class='bar'><a href='/hub/'>← Back to Demo Hub</a> · <a href='/'>KYC Case Desk</a></div>"
            f"<pre>{_html.escape(body)}</pre></body></html>"
        )

    @app.get("/health")
    def health() -> dict:
        db_status = "ok"
        try:
            repo.list_cases()
        except Exception:
            db_status = "error"
        custom_count = 0
        try:
            custom_count = len(custom_repo.list_samples())
        except Exception:
            custom_count = 0
        return {
            "status": "ok",
            "service": "kyc-compliance-assistant",
            "app_version": APP_VERSION,
            "mode": "live-llm" if is_live_reader(active_reader) else "offline-scripted",
            "ocr": "tesseract" if ocr_available() else "unavailable",
            "seeded_count": len(source_cases),
            "benchmark_count": 60,
            "custom_count": custom_count,
            "db_status": db_status,
        }

    @app.get("/ready")
    def ready() -> Response:
        try:
            repo.list_cases()
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ready",
                    "service": "kyc-compliance-assistant",
                    "cases_loaded": len(cases_by_id),
                },
            )
        except Exception as exc:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "service": "kyc-compliance-assistant",
                    "detail": type(exc).__name__,
                },
            )

    # --- samples (seeded + custom) ---
    @app.get("/v1/samples")
    def list_samples(_: Actor = Depends(get_actor)) -> list[dict]:
        items = [
            {"case_id": c["case_id"], "applicant_type": c["applicant_type"],
             "expected_route": c["expected_route"], "is_custom": False}
            for c in source_cases
        ]
        try:
            for sample in custom_repo.list_samples():
                items.append({
                    "case_id": sample["case_id"],
                    "applicant_type": sample.get("applicant_type", "individual"),
                    "expected_route": sample.get("expected_route"),
                    "is_custom": True,
                })
        except Exception:
            pass
        return items

    @app.post("/v1/samples/generate")
    def generate_samples(body: GenerateRequest | None = None, actor: Actor = Depends(get_actor)) -> dict:
        """Regenerate the seeded 60-case benchmark pack deterministically and reload in-memory cases."""
        if actor.role != "maker":
            raise HTTPException(status_code=403, detail="Only a maker can regenerate the seeded sample pack")
        seed = body.seed if body is not None else 42
        generate_dataset(data_root, seed=seed)
        fresh = json.loads((data_root / "cases.json").read_text(encoding="utf-8"))
        source_cases.clear()
        source_cases.extend(fresh)
        cases_by_id.clear()
        cases_by_id.update({case["case_id"]: case for case in fresh})
        route_counts: dict[str, int] = {}
        for case in fresh:
            route = case.get("expected_route", "UNKNOWN")
            route_counts[route] = route_counts.get(route, 0) + 1
        return {
            "seed": seed,
            "total_cases": len(fresh),
            "route_counts": route_counts,
            "auto_cleared": route_counts.get("AUTO_CLEARED", 0),
        }

    @app.get("/v1/custom-samples")
    def list_custom_samples(_: Actor = Depends(get_actor)) -> list[dict]:
        try:
            return custom_repo.list_samples()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/v1/custom-samples")
    def create_custom_sample(body: CustomSampleCreate, actor: Actor = Depends(get_actor)):
        if actor.role != "maker":
            raise HTTPException(status_code=403, detail="Only a maker can create custom samples")
        spec = body.spec
        case_id = body.case_id or spec.case_id
        existing = {s["case_id"] for s in custom_repo.list_samples()}
        case_id = _generate_case_id(existing, case_id)
        spec.case_id = case_id

        rendered = build_custom_kyc_case(spec, case_id=case_id, data_root=data_root)
        now = _iso_now()
        payload = {
            "case_id": case_id,
            "spec": spec.model_dump(mode="json"),
            "rendered": rendered,
            "created_at": now,
            "updated_at": now,
            "is_custom": True,
        }
        custom_repo.save_sample(payload)
        return payload

    @app.get("/v1/custom-samples/{case_id}")
    def get_custom_sample(case_id: str, _: Actor = Depends(get_actor)):
        sample = custom_repo.get_sample(case_id)
        if sample is None:
            raise HTTPException(status_code=404, detail="Unknown custom sample")
        return sample

    @app.put("/v1/custom-samples/{case_id}")
    def update_custom_sample(case_id: str, body: CustomSampleUpdate, actor: Actor = Depends(get_actor)):
        if actor.role != "maker":
            raise HTTPException(status_code=403, detail="Only a maker can edit custom samples")
        existing = custom_repo.get_sample(case_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Unknown custom sample")
        if existing.get("submitted"):
            raise HTTPException(status_code=409, detail="Cannot edit a sample that has been submitted for review")

        spec = body.spec
        spec.case_id = case_id
        rendered = build_custom_kyc_case(spec, case_id=case_id, data_root=data_root)
        now = _iso_now()
        payload = {
            "case_id": case_id,
            "spec": spec.model_dump(mode="json"),
            "rendered": rendered,
            "created_at": existing.get("created_at", now),
            "updated_at": now,
            "is_custom": True,
            "submitted": existing.get("submitted", False),
        }
        custom_repo.save_sample(payload)
        return payload

    @app.delete("/v1/custom-samples/{case_id}")
    def delete_custom_sample(case_id: str, actor: Actor = Depends(get_actor)):
        if actor.role != "maker":
            raise HTTPException(status_code=403, detail="Only a maker can delete custom samples")
        existing = custom_repo.get_sample(case_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Unknown custom sample")
        if existing.get("submitted"):
            raise HTTPException(status_code=409, detail="Cannot delete a sample that has been submitted for review")
        removed = custom_repo.delete_sample(case_id)
        if removed:
            import shutil
            custom_dir = data_root / "custom" / case_id
            if custom_dir.is_dir():
                shutil.rmtree(custom_dir, ignore_errors=True)
        return {"deleted": removed}

    # --- cases (seeded + custom submission) ---
    @app.get("/v1/cases")
    def list_cases(_: Actor = Depends(get_actor)) -> list[dict]:
        return repo.list_cases()

    @app.post("/v1/cases")
    def submit_case(body: CaseSubmission, actor: Actor = Depends(get_actor)) -> Response:
        if actor.role != "maker":
            raise HTTPException(status_code=403, detail="Only a maker can submit a case")
        source = cases_by_id.get(body.case_id)
        custom = None
        if source is None:
            custom = custom_repo.get_sample(body.case_id)
            if custom is None:
                raise HTTPException(status_code=404, detail="Unknown synthetic case")
            source = custom["rendered"]
        existing = repo.get_case(body.case_id)
        if existing:
            payload = existing
        else:
            document_review = inspect_case_documents(source, data_root, reader=active_reader)
            verification_case, grounded = build_case_from_extractions(source, document_review)
            checks, route = evaluate_case(verification_case, quote_grounding_ok=grounded)
            audit_metadata = build_audit_metadata(document_review)
            payload = {
                "case_id": body.case_id, "applicant_type": source["applicant_type"],
                "route": route.value, "status": "PENDING_REVIEW" if route != CaseRoute.AUTO_CLEARED else "AUTO_CLEARED",
                "version": 1, "reference_date": source["reference_date"],
                "flaws": source["flaws"], "checks": [c.model_dump(mode="json") for c in checks],
                "summary": rag.draft_case_summary(checks).model_dump(mode="json"),
                "documents": [
                    {
                        "filename": item["metadata"]["filename"],
                        "doc_type": item["metadata"]["declared_type"] or item["metadata"]["routed_type"],
                        "sha256": item["metadata"]["sha256"],
                        "has_text_layer": item["metadata"]["has_text_layer"],
                        "text_source": item["metadata"]["text_source"],
                        "ocr_applied": item["metadata"]["ocr_applied"],
                        "ocr_engine": item["metadata"]["ocr_engine"],
                        "ocr_confidence": item["metadata"]["ocr_confidence"],
                        "page_count": item["metadata"]["page_count"],
                        "intake_warnings": item["metadata"]["intake_warnings"],
                        "suspicious_keywords": item["metadata"]["suspicious_keywords"],
                    }
                    for item in document_review
                ],
                "document_review": document_review,
                "audit_metadata": audit_metadata.model_dump(mode="json"),
                "is_custom": custom is not None,
            }
            repo.save_case(
                payload,
                event=(actor.actor_id, "case_submitted", {"route": payload["route"], "is_custom": bool(custom)}),
                audit_metadata=audit_metadata,
            )
            if custom:
                custom_repo.save_sample({**custom, "submitted": True, "updated_at": _iso_now()})
        if existing:
            repo.append_event(
                body.case_id, actor.actor_id, "case_submitted", {"route": payload["route"]},
                audit_metadata=resolve_audit_metadata(payload),
            )
        return Response(
            content=json.dumps(payload), media_type="application/json",
            headers={"ETag": f'"{payload["version"]}"'},
        )

    @app.get("/v1/review-queue")
    def review_queue(_: Actor = Depends(get_actor)) -> list[dict]:
        return [c for c in repo.list_cases() if c["status"] in {"PENDING_REVIEW", "REQUESTED_INFO"}]

    @app.get("/v1/cases/{case_id}")
    def get_case(case_id: str, _: Actor = Depends(get_actor)) -> Response:
        payload = repo.get_case(case_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        return Response(
            content=json.dumps(payload), media_type="application/json",
            headers={"ETag": f'"{payload["version"]}"'},
        )

    @app.post("/v1/cases/{case_id}/decision")
    def decide(
        case_id: str, body: DecisionRequest, if_match: str | None = Header(default=None),
        actor: Actor = Depends(get_actor),
    ) -> Response:
        if actor.role != "checker":
            raise HTTPException(status_code=403, detail="Only a checker can record a decision")
        if not if_match:
            raise HTTPException(status_code=412, detail="If-Match with the current ETag is required")
        current = repo.get_case(case_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        try:
            expected_version = int(if_match.strip('"'))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Malformed If-Match version") from exc
        if expected_version != current["version"]:
            raise HTTPException(status_code=412, detail="Case version changed")
        if current["status"] not in {"PENDING_REVIEW", "REQUESTED_INFO"}:
            raise HTTPException(status_code=409, detail="Case is not awaiting a checker decision")
        updated = dict(current)
        updated["version"] += 1
        updated["status"] = {"approve": "APPROVED", "reject": "REJECTED",
                             "request_info": "REQUESTED_INFO"}[body.outcome]
        updated["decision"] = {"actor": actor.actor_id, "outcome": body.outcome, "note": _redact(body.note)}
        audit_metadata = resolve_audit_metadata(current)
        updated["audit_metadata"] = audit_metadata.model_dump(mode="json")
        try:
            repo.save_case(
                updated, expected_version=expected_version,
                event=(actor.actor_id, "decision_recorded", {
                    "outcome": body.outcome, "note": _redact(body.note),
                    "from_version": expected_version,
                }),
                audit_metadata=audit_metadata,
            )
        except VersionConflictError as exc:
            raise HTTPException(status_code=412, detail=str(exc)) from exc
        return Response(
            content=json.dumps(updated), media_type="application/json",
            headers={"ETag": f'"{updated["version"]}"'},
        )

    @app.post("/v1/cases/{case_id}/questions")
    def ask_policy(case_id: str, body: QuestionRequest, _: Actor = Depends(get_actor)) -> dict:
        if repo.get_case(case_id) is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        return rag.answer(body.question).model_dump(mode="json")

    @app.get("/v1/cases/{case_id}/audit")
    def audit(case_id: str, _: Actor = Depends(get_actor)) -> list[dict]:
        if repo.get_case(case_id) is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        return repo.list_events(case_id)

    @app.get("/v1/cases/{case_id}/audit-verify")
    def audit_verify(case_id: str, _: Actor = Depends(get_actor)) -> dict:
        if repo.get_case(case_id) is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        return {"case_id": case_id, **repo.verify_event_chain(case_id)}

    @app.get("/v1/cases/{case_id}/evidence")
    def case_evidence(case_id: str, _: Actor = Depends(get_actor)) -> dict:
        """Return grounded field evidence with source text-layer quote spans for reviewer UI."""
        payload = repo.get_case(case_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        from kyc_assistant.models.enums import DocType
        from kyc_assistant.pipeline.grounding import locate_quote_span
        from kyc_assistant.pipeline.intake import inspect_pdf

        source = cases_by_id.get(case_id)
        if source is None:
            custom = custom_repo.get_sample(case_id)
            source = custom["rendered"] if custom else None
        source_docs = source.get("documents", []) if isinstance(source, dict) else []
        review_items = payload.get("document_review") or []
        documents_out: list[dict] = []
        for idx, item in enumerate(review_items):
            meta = item.get("metadata") or {}
            doc_text = ""
            if idx < len(source_docs) and source_docs[idx].get("path"):
                pdf_path = data_root / source_docs[idx]["path"]
                if pdf_path.exists():
                    declared_raw = source_docs[idx].get("doc_type") or meta.get("declared_type")
                    declared = DocType(declared_raw) if declared_raw else None
                    _doc_meta, doc_text = inspect_pdf(pdf_path, declared_type=declared, enable_ocr=False)
            fields_out: list[dict] = []
            for field in item.get("grounded_fields") or []:
                span = locate_quote_span(field.get("quote"), doc_text) if doc_text else None
                fields_out.append({
                    "field_name": field.get("field_name"),
                    "value": field.get("value"),
                    "quote": field.get("quote"),
                    "quote_found": field.get("quote_found", False),
                    "value_matches_quote": field.get("value_matches_quote", False),
                    "grounding_mode": field.get("grounding_mode"),
                    "confidence": field.get("confidence"),
                    "uncertainty_flags": field.get("uncertainty_flags", []),
                    "span": span,
                })
            documents_out.append({
                "filename": meta.get("filename"),
                "doc_type": meta.get("declared_type") or meta.get("routed_type"),
                "page_count": meta.get("page_count"),
                "has_text_layer": meta.get("has_text_layer"),
                "text_source": meta.get("text_source"),
                "fields": fields_out,
            })
        return {"case_id": case_id, "documents": documents_out}

    @app.get("/v1/cases/{case_id}/kyb-summary")
    def kyb_summary(case_id: str, _: Actor = Depends(get_actor)) -> dict:
        """Summarize deterministic KYB/corporate ownership and compliance check status."""
        payload = repo.get_case(case_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        checks = payload.get("checks") or []
        counts = {"PASS": 0, "FAIL": 0, "UNKNOWN": 0}
        kyb_checks: list[dict] = []
        attention_checks: list[dict] = []
        for chk in checks:
            status = str(chk.get("status", "UNKNOWN")).upper()
            counts[status] = counts.get(status, 0) + 1
            cid = str(chk.get("check_id") or chk.get("rule_id") or "").lower()
            label = str(chk.get("label") or chk.get("summary") or chk.get("message") or "")
            entry = {
                "check_id": chk.get("check_id") or chk.get("rule_id"),
                "status": status,
                "reason": chk.get("reason") or chk.get("detail") or label,
            }
            if any(tok in cid for tok in ("company", "ubo", "corp", "owner", "registry", "beneficial")):
                kyb_checks.append(entry)
            if status != "PASS":
                attention_checks.append(entry)
        return {
            "case_id": case_id,
            "applicant_type": payload.get("applicant_type"),
            "is_corporate": payload.get("applicant_type") == "corporate",
            "route": payload.get("route"),
            "status": payload.get("status"),
            "check_counts": counts,
            "kyb_checks": kyb_checks,
            "attention_checks": attention_checks,
        }

    @app.get("/v1/analytics")
    def portfolio_analytics(_: Actor = Depends(get_actor)) -> dict:
        """Compute deterministic route, status, applicant-type, and audit integrity metrics."""
        cases = repo.list_cases()
        by_route: dict[str, int] = {}
        by_status: dict[str, int] = {}
        by_type: dict[str, int] = {}
        fail_checks = 0
        unknown_checks = 0
        for c in cases:
            r = str(c.get("route", "UNKNOWN"))
            s = str(c.get("status", "UNKNOWN"))
            t = str(c.get("applicant_type", "unknown"))
            by_route[r] = by_route.get(r, 0) + 1
            by_status[s] = by_status.get(s, 0) + 1
            by_type[t] = by_type.get(t, 0) + 1
            for chk in c.get("checks") or []:
                st = str(chk.get("status", "")).upper()
                if st == "FAIL":
                    fail_checks += 1
                elif st == "UNKNOWN":
                    unknown_checks += 1
        chain = repo.verify_event_chain()
        return {
            "total_cases": len(cases),
            "by_route": dict(sorted(by_route.items())),
            "by_status": dict(sorted(by_status.items())),
            "by_applicant_type": dict(sorted(by_type.items())),
            "failed_checks": fail_checks,
            "unknown_checks": unknown_checks,
            "audit_events_checked": chain["checked"],
            "audit_chain_valid": bool(chain["valid"]),
        }

    @app.get("/v1/cases/{case_id}/export")
    def export_case_bundle(case_id: str, _: Actor = Depends(get_actor)) -> dict:
        """Export a single tamper-evident JSON audit bundle for a submitted KYC case."""
        payload = repo.get_case(case_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="Case not submitted")
        return {
            "case_id": case_id,
            "exported_at": _iso_now(),
            "case": payload,
            "kyb_summary": kyb_summary(case_id, _),
            "evidence": case_evidence(case_id, _),
            "audit_events": repo.list_events(case_id),
            "audit_verify": repo.verify_event_chain(case_id),
        }

    @app.get("/v1/custom-sample-options")
    def custom_sample_options(_: Actor = Depends(get_actor)) -> dict:
        return {
            "scenarios": [
                {"id": key, "label": meta["label"], "corporate": meta["corporate"], "route": meta["route"]}
                for key, meta in SCENARIOS.items()
            ],
            "corporate_scenarios": sorted(CORPORATE_SCENARIOS),
            "applicant_types": ["individual", "corporate"],
            "default_spec": KycSampleInput().model_dump(mode="json"),
        }

    return app
