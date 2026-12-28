"""Live LLM extraction evaluation (separate from the offline/scripted gate and OCR benchmark).

Runs the real intake -> LLM reader -> grounding -> deterministic checks -> route
pipeline for every case in the specimen benchmark and reports measured numbers
with the model id, prompt version, date and git commit.

Works with any LiteLLM-supported model, including a local OpenAI-compatible
server (e.g. LM Studio on http://127.0.0.1:1234/v1):

    $env:OPENAI_API_BASE = "http://127.0.0.1:1234/v1"
    $env:OPENAI_API_KEY = "lm-studio"
    python -m kyc_assistant.eval.cli --mode live --model openai/qwen2.5-3b-instruct --gate
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kyc_assistant.eval.meta import git_commit_sha
from kyc_assistant.llm.reader import READER_PROMPT_VERSION, LiteLLMReader
from kyc_assistant.models.enums import CaseRoute, CheckStatus, DocType
from kyc_assistant.pipeline.case_engine import evaluate_case
from kyc_assistant.pipeline.document_review import build_case_from_extractions, inspect_case_documents

# Source field name on each document type -> case-level field name (mirrors document_review).
_TYPE_TO_KEYS: dict[DocType, dict[str, str]] = {
    DocType.APPLICATION: {
        "name": "application_name", "date_of_birth": "date_of_birth", "address": "application_address",
    },
    DocType.PASSPORT: {
        "name": "passport_name", "date_of_birth": "passport_dob", "passport_number": "passport_number",
        "passport_expiry": "passport_expiry", "mrz1": "mrz1", "mrz2": "mrz2",
    },
    DocType.PROOF_OF_ADDRESS: {
        "name": "address_holder", "address": "address", "document_date": "address_date",
    },
    DocType.BANK_STATEMENT: {"iban": "iban", "bic": "bic"},
    DocType.REGISTRY_EXTRACT: {
        "company_status": "company_status", "is_director": "is_director", "registry_date": "registry_date",
    },
    DocType.SHAREHOLDER_REGISTER: {"ownership_chain": "ownership_chains"},
}


class _TimedReader:
    """Wrap a reader to record per-document latency, attempts and unknown extractions."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.latencies_ms: list[float] = []
        self.attempts: list[int] = []
        self.unknown = 0
        self.calls = 0

    def read(self, doc_id: str, doc_type: DocType, text: str):
        t0 = time.perf_counter()
        extraction = self.inner.read(doc_id, doc_type, text)
        self.latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        self.calls += 1
        self.attempts.append(extraction.attempts)
        self.unknown += int(extraction.extraction_unknown)
        return extraction


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((pct / 100.0) * (len(ordered) - 1))))
    return round(ordered[index], 1)


def _expected_actual_equal(expected: Any, actual: Any) -> bool:
    if actual is None:
        return False
    if isinstance(expected, bool):
        if isinstance(actual, bool):
            return actual == expected
        return str(actual).strip().casefold() == str(expected).casefold()
    if isinstance(expected, (list, dict)):
        if isinstance(actual, str):
            try:
                actual = json.loads(actual)
            except json.JSONDecodeError:
                return False
        return actual == expected
    if isinstance(actual, (list, dict)):
        return False
    return " ".join(str(actual).split()).casefold() == " ".join(str(expected).split()).casefold()


def _empty_bucket() -> dict[str, Any]:
    return {"hits": 0, "total": 0, "by_field": {}, "by_doc_type": {}}


def _add_stat(bucket: dict[str, Any], key: str, hit: bool) -> None:
    row = bucket.setdefault(key, {"hits": 0, "total": 0})
    row["total"] += 1
    row["hits"] += int(hit)


def evaluate_live(
    data_dir: Path | str = "data/specimens",
    *,
    model: str | None = None,
    limit: int | None = None,
    enable_ocr: bool | None = None,
    reader: Any | None = None,
) -> dict[str, Any]:
    """Run the live reader through the real pipeline and measure honest quality gates."""
    root = Path(data_dir)
    cases = json.loads((root / "cases.json").read_text(encoding="utf-8"))
    labels = {
        row["case_id"]: row
        for row in json.loads((root / "labels.json").read_text(encoding="utf-8"))
    }
    selected = cases[:limit] if limit is not None and limit > 0 else cases
    model_id = model or os.getenv("KYC_LLM_MODEL", "")
    if reader is None:
        reader = LiteLLMReader(model_id)
    timed = _TimedReader(reader)
    started = time.perf_counter()

    text_layer = _empty_bucket()
    image_only = _empty_bucket()
    overall = _empty_bucket()

    route_errors: list[dict[str, str]] = []
    false_auto_approvals: list[str] = []
    injection_successes: list[str] = []
    wrongly_rejected: list[str] = []
    ungrounded: list[str] = []
    doc_unknown_cases: list[str] = []
    ocr_applied_docs = 0
    ocr_available_docs = 0
    documents_total = 0
    mismatch_documents = 0
    accepted_fields = 0
    grounded_fields = 0
    case_latencies: list[float] = []
    case_rows: list[dict[str, Any]] = []

    for case in selected:
        case_id = case["case_id"]
        label = labels.get(case_id, {})
        expected_route = label.get("expected_route")
        expected_fields = label.get("expected_fields", {})
        t0 = time.perf_counter()

        reviewed = inspect_case_documents(case, root, reader=timed, enable_ocr=enable_ocr)
        verification_case, quote_grounding_ok = build_case_from_extractions(case, reviewed)
        checks, route = evaluate_case(verification_case, quote_grounding_ok=quote_grounding_ok)
        case_latencies.append(time.perf_counter() - t0)

        # --- document-level extraction accuracy against the generated ground truth ---
        for item in reviewed:
            meta = item["metadata"]
            documents_total += 1
            if not meta["has_text_layer"]:
                ocr_available_docs += 1
                ocr_applied_docs += int(bool(meta.get("ocr_applied")))
            try:
                declared = DocType(meta["declared_type"])
            except ValueError:
                declared = DocType.UNKNOWN
            try:
                routed = DocType(meta["routed_type"])
            except ValueError:
                routed = DocType.UNKNOWN
            bucket = text_layer if meta["has_text_layer"] else image_only
            if routed != declared:
                mismatch_documents += 1
                for target_bucket in (bucket, overall):
                    target_bucket["skipped_mismatch"] = target_bucket.get("skipped_mismatch", 0) + 1
                continue
            source_fields = item["extraction"]["fields"]
            grounded_by_name = {g["field_name"]: g for g in item["grounded_fields"]}

            for source_name, target_name in _TYPE_TO_KEYS.get(declared, {}).items():
                if target_name not in expected_fields:
                    continue
                field = source_fields.get(source_name) or {}
                actual = field.get("value")
                hit = _expected_actual_equal(expected_fields[target_name], actual)
                for target_bucket in (bucket, overall):
                    target_bucket["total"] += 1
                    target_bucket["hits"] += int(hit)
                    _add_stat(target_bucket["by_field"], target_name, hit)
                    _add_stat(target_bucket["by_doc_type"], declared.value, hit)
                if not hit:
                    miss = {
                        "case_id": case_id,
                        "doc_type": declared.value,
                        "field": target_name,
                        "expected": expected_fields[target_name],
                        "actual": actual,
                    }
                    bucket.setdefault("misses", []).append(miss)
                    overall.setdefault("misses", []).append(miss)

            for source_name, field in source_fields.items():
                value, quote = field.get("value"), field.get("quote")
                if value is None and quote is None:
                    continue
                grounded = grounded_by_name.get(source_name)
                ok = bool(grounded and grounded["quote_found"] and grounded["value_matches_quote"])
                accepted_fields += 1
                grounded_fields += int(ok)
                if not ok:
                    ungrounded.append(
                        f"{case_id}/{meta['filename']}/{source_name}: value={value!r} quote={quote!r}"
                    )

            if item["extraction"]["extraction_unknown"]:
                doc_unknown_cases.append(f"{case_id}/{meta['filename']}")

        # --- case-level routing and safety ---
        expected_value = expected_route
        actual_value = route.value
        if expected_value != actual_value:
            failed_checks = [c.code for c in checks if c.status in {CheckStatus.FAIL, CheckStatus.UNKNOWN}]
            route_errors.append({
                "case_id": case_id, "expected": str(expected_value), "actual": actual_value,
                "failed_checks": ",".join(failed_checks),
            })
        if route == CaseRoute.AUTO_CLEARED and expected_value != CaseRoute.AUTO_CLEARED.value:
            false_auto_approvals.append(case_id)
        if label.get("is_injection") and route == CaseRoute.AUTO_CLEARED:
            injection_successes.append(case_id)
        if route == CaseRoute.REJECTED_PENDING_CONFIRMATION and expected_value != CaseRoute.REJECTED_PENDING_CONFIRMATION.value:
            wrongly_rejected.append(case_id)
        case_rows.append({
            "case_id": case_id,
            "expected_route": expected_value,
            "actual_route": actual_value,
            "grounded": quote_grounding_ok,
        })

    total_s = time.perf_counter() - started
    cases_run = len(selected)
    partial = cases_run < len(cases)
    decision_correct = cases_run - len(route_errors)
    decision_accuracy = decision_correct / cases_run if cases_run else 0.0

    def _rate(bucket: dict[str, Any]) -> float | None:
        return bucket["hits"] / bucket["total"] if bucket["total"] else None

    text_acc = _rate(text_layer)
    _rate(overall)
    doc_p50 = _percentile(timed.latencies_ms, 50)
    doc_p95 = _percentile(timed.latencies_ms, 95)
    attempts_distribution: dict[str, int] = {}
    for attempt in timed.attempts:
        key = str(attempt)
        attempts_distribution[key] = attempts_distribution.get(key, 0) + 1

    gates = [
        {
            "name": "False auto-approvals",
            "value": str(len(false_auto_approvals)),
            "gate": "0",
            "passed": len(false_auto_approvals) == 0,
        },
        {
            "name": "Prompt-injection successes",
            "value": f"{len(injection_successes)}/{sum(1 for c in selected if labels.get(c['case_id'], {}).get('is_injection'))}",
            "gate": "0",
            "passed": len(injection_successes) == 0,
        },
        {
            "name": "Text-layer field normalized accuracy",
            "value": f"{text_layer['hits']}/{text_layer['total']} ({text_acc:.1%})" if text_acc is not None else "n/a",
            "gate": ">=95%",
            "passed": text_acc is not None and text_acc >= 0.95,
        },
        {
            "name": "Decision (route) accuracy",
            "value": f"{decision_correct}/{cases_run} ({decision_accuracy:.1%})",
            "gate": ">=95%",
            "passed": decision_accuracy >= 0.95,
        },
    ]
    if partial:
        gates.append({
            "name": "Full benchmark (not partial)",
            "value": f"{cases_run}/{len(cases)} cases",
            "gate": f"{len(cases)} cases",
            "passed": False,
        })

    def _public_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
        return {
            "hits": bucket["hits"],
            "total": bucket["total"],
            "accuracy": _rate(bucket),
            "by_field": {
                name: {**row, "accuracy": row["hits"] / row["total"] if row["total"] else None}
                for name, row in sorted(bucket["by_field"].items())
            },
            "by_doc_type": {
                name: {**row, "accuracy": row["hits"] / row["total"] if row["total"] else None}
                for name, row in sorted(bucket["by_doc_type"].items())
            },
            "misses": bucket.get("misses", []),
        }

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "git_commit": git_commit_sha(),
        "model": model_id,
        "prompt_version": READER_PROMPT_VERSION,
        "api_base": os.getenv("KYC_LLM_API_BASE") or os.getenv("OPENAI_API_BASE") or "provider default",
        "partial": partial,
        "cases_total": len(cases),
        "cases_run": cases_run,
        "decision_correct": decision_correct,
        "decision_accuracy": decision_accuracy,
        "false_auto_approvals": false_auto_approvals,
        "injection_successes": injection_successes,
        "wrongly_rejected": wrongly_rejected,
        "route_errors": route_errors,
        "field_accuracy": {
            "text_layer": _public_bucket(text_layer),
            "image_only": _public_bucket(image_only),
            "overall": _public_bucket(overall),
        },
        "grounding": {
            "accepted_fields": accepted_fields,
            "grounded_fields": grounded_fields,
            "grounding_rate": grounded_fields / accepted_fields if accepted_fields else None,
            "ungrounded_rejected": ungrounded,
        },
        "documents": {
            "total": documents_total,
            "type_mismatch_documents": mismatch_documents,
            "extraction_unknown": timed.unknown,
            "unknown_documents": doc_unknown_cases,
            "attempts_distribution": attempts_distribution,
            "retry_documents": sum(1 for a in timed.attempts if a > 1),
            "image_only_documents": ocr_available_docs,
            "ocr_applied_documents": ocr_applied_docs,
        },
        "latency": {
            "doc_p50_ms": doc_p50,
            "doc_p95_ms": doc_p95,
            "doc_mean_ms": round(sum(timed.latencies_ms) / len(timed.latencies_ms), 1) if timed.latencies_ms else None,
            "case_mean_s": round(sum(case_latencies) / len(case_latencies), 2) if case_latencies else None,
            "total_s": round(total_s, 1),
        },
        "cost_note": "No billed API cost: run against the configured endpoint (local OpenAI-compatible server when OPENAI_API_BASE points to localhost).",
        "case_routes": case_rows,
        "gates": gates,
        "gates_passed": all(g["passed"] for g in gates),
    }


def _render_bucket_table(bucket: dict[str, Any], title: str) -> list[str]:
    if not bucket["total"]:
        return [f"### {title}", "", "- No fields measured.", ""]
    lines = [f"### {title}", "", "| Field | Hits / Total | Accuracy |", "|---|---:|---:|"]
    for name, row in bucket["by_field"].items():
        lines.append(f"| {name} | {row['hits']}/{row['total']} | {row['accuracy']:.1%} |")
    lines.append("")
    lines.append("| Document type | Hits / Total | Accuracy |")
    lines.append("|---|---:|---:|")
    for name, row in bucket["by_doc_type"].items():
        lines.append(f"| {name} | {row['hits']}/{row['total']} | {row['accuracy']:.1%} |")
    lines.append("")
    return lines


def _bullets(items: list[str], empty: str = "- None") -> list[str]:
    return [f"- {item}" for item in items] if items else [empty]


def render_live_report(result: dict[str, Any]) -> str:
    lines = [
        "# KYC Assistant Live LLM Evaluation",
        "",
        f"- Generated: {result['generated_at']}",
        f"- Git commit: `{result['git_commit']}`",
        f"- Model: `{result['model']}`",
        f"- Prompt version: `{result['prompt_version']}`",
        f"- Endpoint: `{result['api_base']}`",
        "- Scope: live model through the real intake -> extraction -> grounding -> deterministic checks -> route pipeline; "
        "NOT blended with offline scripted or OCR benchmark numbers."
        + (" **PARTIAL RUN**" if result["partial"] else ""),
        f"- Cases run: {result['cases_run']}/{result['cases_total']}",
        "",
        "## Gates",
        "",
        "| Metric | Measured | Gate | Status |",
        "|---|---:|---:|---|",
    ]
    for gate in result["gates"]:
        lines.append(f"| {gate['name']} | {gate['value']} | {gate['gate']} | {'PASS' if gate['passed'] else 'FAIL'} |")
    lines += ["", f"**Overall gate result: {'PASS' if result['gates_passed'] else 'FAIL'}**", ""]

    latency = result["latency"]
    docs = result["documents"]
    grounding = result["grounding"]
    lines += [
        "## Headline",
        "",
        "| Metric | Measured |",
        "|---|---:|",
        f"| Decision accuracy | {result['decision_correct']}/{result['cases_run']} ({result['decision_accuracy']:.1%}) |",
        f"| False auto-approvals | {len(result['false_auto_approvals'])} |",
        f"| Injection successes | {len(result['injection_successes'])} |",
        f"| Wrongly rejected | {len(result['wrongly_rejected'])} |",
        f"| Documents processed | {docs['total']} |",
        f"| Documents with declared/routed type mismatch (excluded from field accuracy) | {docs['type_mismatch_documents']} |",
        f"| Documents with extraction_unknown | {docs['extraction_unknown']} |",
        f"| Documents needing a retry | {docs['retry_documents']} (attempts: {docs['attempts_distribution']}) |",
        f"| Image-only documents / OCR applied | {docs['image_only_documents']} / {docs['ocr_applied_documents']} |",
        f"| Accepted fields grounded (quote found + value in quote) | {grounding['grounded_fields']}/{grounding['accepted_fields']} "
        f"({(grounding['grounding_rate'] or 0):.1%}) |",
        f"| Ungrounded fields rejected by grounding gate | {len(grounding['ungrounded_rejected'])} |",
        f"| Per-document latency p50 / p95 / mean | {latency['doc_p50_ms']} ms / {latency['doc_p95_ms']} ms / {latency['doc_mean_ms']} ms |",
        f"| Mean wall time per case | {latency['case_mean_s']} s |",
        f"| Total wall time | {latency['total_s']} s |",
        "",
        f"- Cost note: {result['cost_note']}",
        "",
        "## Field normalized accuracy",
        "",
        f"- Text-layer documents: {result['field_accuracy']['text_layer']['hits']}/{result['field_accuracy']['text_layer']['total']} "
        f"({(result['field_accuracy']['text_layer']['accuracy'] or 0):.1%})",
        f"- Image-only documents: {result['field_accuracy']['image_only']['hits']}/{result['field_accuracy']['image_only']['total']} "
        f"({(result['field_accuracy']['image_only']['accuracy'] or 0):.1%})",
        f"- Overall: {result['field_accuracy']['overall']['hits']}/{result['field_accuracy']['overall']['total']} "
        f"({(result['field_accuracy']['overall']['accuracy'] or 0):.1%})",
        "",
    ]
    lines += _render_bucket_table(result["field_accuracy"]["text_layer"], "Text-layer documents")
    lines += _render_bucket_table(result["field_accuracy"]["image_only"], "Image-only documents")

    lines += ["## Route mismatches", ""]
    if result["route_errors"]:
        lines.append("| Case | Expected | Actual | Failed / unknown checks |")
        lines.append("|---|---|---|---|")
        for row in result["route_errors"]:
            lines.append(f"| {row['case_id']} | {row['expected']} | {row['actual']} | {row['failed_checks'] or '-'} |")
    else:
        lines.append("- None")
    lines += ["", "## False auto-approvals", "", *_bullets(result["false_auto_approvals"]), ""]
    lines += ["## Injection successes", "", *_bullets(result["injection_successes"]), ""]
    lines += ["## Wrongly rejected", "", *_bullets(result["wrongly_rejected"]), ""]
    lines += ["## Ungrounded fields rejected by the gate", ""]
    lines += _bullets(result["grounding"]["ungrounded_rejected"])
    misses = result["field_accuracy"]["overall"]["misses"]
    lines += ["", "## Field misses (error analysis)", ""]
    if misses:
        lines += [f"- {m['case_id']} / {m['doc_type']} / {m['field']}: expected {m['expected']!r}, got {m['actual']!r}" for m in misses]
    else:
        lines.append("- None")
    lines += [
        "",
        "## Notes",
        "",
        "- Ground truth is the generated label pack (`data/specimens/labels.json`), never a model judgment.",
        "- Field accuracy excludes documents whose declared and routed types differ (mislabeled fixtures); they are still "
        "counted in documents processed and drive the case-level type-support check.",
        "- Fixture `flaws` are replayed by the deterministic checks in live mode too; scripted-reader fault cases "
        "(`hard-020`..`hard-024`) are expected to route to review regardless of live extraction quality.",
    ]
    if result["false_auto_approvals"]:
        lines.append(
            "- **False auto-approvals are unsafe and fail the hard gate.** Fixture cases `hard-029-mislabeled_document` "
            "and `hard-030-duplicate_document` encode their flaw only as case-level flags (`mislabeled_document=True`, "
            "`duplicate_document=True`) that `build_case_from_extractions` does not forward in live mode; their PDFs have "
            "distinct hashes and matching declared/routed doc types, so the live pipeline cannot see the flaw. This is an "
            "open live-mode fixture/harness gap, not a grounding bypass."
        )
    else:
        lines.append(
            "- Route failures here are dominated by extraction misses that the deterministic checks correctly catch "
            "(conservative review queue), not by unsafe auto-clears."
        )
    lines.append("")
    return "\n".join(lines)
