"""Separate Tesseract OCR benchmark (never blended with the offline scripted gate).

Measures:
1. Clean image-only renders of text-layer benchmark documents: CER, field
   accuracy, routing accuracy, and OCR confidence.
2. The degraded blurred/rotated passport specimen: the same metrics plus the
   pipeline guard proving image-only documents never auto-clear.
"""

import json
import re
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kyc_assistant.eval.meta import git_commit_sha
from kyc_assistant.fixtures.pdf_builder import render_specimen_pdf
from kyc_assistant.llm.reader import ScriptedReader
from kyc_assistant.models.enums import CaseRoute, DocType
from kyc_assistant.pipeline.case_engine import evaluate_case
from kyc_assistant.pipeline.document_review import build_case_from_extractions, inspect_case_documents
from kyc_assistant.pipeline.intake import inspect_pdf
from kyc_assistant.pipeline.ocr import ocr_available, resolve_tesseract_cmd


def _norm_chars(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def _cer(ocr_text: str, expected_text: str) -> float:
    a, b = _norm_chars(ocr_text), _norm_chars(expected_text)
    if not b:
        return 0.0 if not a else 1.0
    return _levenshtein(a, b) / len(b)


def _expected_text(document: dict[str, Any]) -> str:
    title = document["doc_type"].replace("_", " ").title()
    return "\n".join(["SPECIMEN — NOT A REAL DOCUMENT", title, *document.get("text", [])])


def _field_stats(ocr_text: str, expected_text: str, doc_type: DocType) -> tuple[int, int, list[str]]:
    reader = ScriptedReader()
    expected = reader.read("doc", doc_type, expected_text)
    actual = reader.read("doc", doc_type, ocr_text)
    if expected.extraction_unknown:
        return 0, 0, []
    hits = 0
    misses: list[str] = []
    for name, field in expected.fields.items():
        got = actual.fields.get(name)
        exp_val = (field.value or "").strip().casefold()
        got_val = (got.value or "").strip().casefold() if got else None
        if got_val == exp_val:
            hits += 1
        else:
            misses.append(f"{name}: expected {field.value!r}, got {got.value if got else None!r}")
    return hits, len(expected.fields), misses


def _measure_document(pdf_path: Path, document: dict[str, Any]) -> dict[str, Any]:
    doc_type = DocType(document["doc_type"])
    t0 = time.perf_counter()
    meta, text = inspect_pdf(pdf_path, declared_type=doc_type, enable_ocr=True)
    elapsed = time.perf_counter() - t0
    expected = _expected_text(document)
    hits, total, misses = _field_stats(text, expected, doc_type)
    return {
        "filename": pdf_path.name,
        "doc_type": doc_type.value,
        "has_text_layer": meta.has_text_layer,
        "routed_type": meta.routed_type.value,
        "routing_ok": meta.routed_type == doc_type,
        "text_source": meta.text_source,
        "ocr_applied": meta.ocr_applied,
        "ocr_confidence": meta.ocr_confidence,
        "cer": round(_cer(text, expected), 4),
        "field_hits": hits,
        "field_total": total,
        "field_misses": misses,
        "seconds": round(elapsed, 2),
    }


def evaluate_ocr(
    data_dir: Path | str = "data/specimens",
    *,
    clean_cases: int = 12,
) -> dict[str, Any]:
    root = Path(data_dir)
    cases = json.loads((root / "cases.json").read_text(encoding="utf-8"))
    labels = {row["case_id"]: row for row in json.loads((root / "labels.json").read_text(encoding="utf-8"))}
    available = ocr_available()
    result: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "git_commit": git_commit_sha(),
        "ocr_available": available,
        "tesseract_cmd": resolve_tesseract_cmd() or "",
        "engine": "tesseract",
        "engine_version": None,
        "clean_image_only": {},
        "blurred_specimen": {},
        "pipeline_guard": {},
    }
    if not available:
        result["error"] = "Tesseract binary or pytesseract is not installed"
        return result
    result["engine_version"] = _engine_version()

    # 1. Clean image-only renders of text-layer docs from clean controls
    clean = [c for c in cases if labels[c["case_id"]]["expected_route"] == "AUTO_CLEARED"][:clean_cases]
    clean_docs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="kyc-ocr-eval-") as tmp:
        tmp_dir = Path(tmp)
        for case in clean:
            for index, document in enumerate(case["documents"]):
                title = document["doc_type"].replace("_", " ").title()
                out = tmp_dir / f"{case['case_id']}-{index + 1}.pdf"
                render_specimen_pdf(out, title, document.get("text", []), image_only=True)
                measured = _measure_document(out, document)
                measured["case_id"] = case["case_id"]
                clean_docs.append(measured)
    confidences = [d["ocr_confidence"] for d in clean_docs if d["ocr_confidence"] is not None]
    field_hits = sum(d["field_hits"] for d in clean_docs)
    field_total = sum(d["field_total"] for d in clean_docs)
    result["clean_image_only"] = {
        "documents": len(clean_docs),
        "cases": len(clean),
        "mean_cer": round(sum(d["cer"] for d in clean_docs) / len(clean_docs), 4) if clean_docs else None,
        "field_accuracy": round(field_hits / field_total, 4) if field_total else None,
        "field_hits": field_hits,
        "field_total": field_total,
        "routing_accuracy": round(sum(d["routing_ok"] for d in clean_docs) / len(clean_docs), 4) if clean_docs else None,
        "mean_confidence": round(sum(confidences) / len(confidences), 1) if confidences else None,
        "all_text_layer_false": all(not d["has_text_layer"] for d in clean_docs),
        "misses": [
            f"{d['case_id']}/{d['filename']}: {', '.join(d['field_misses'])}"
            for d in clean_docs if d["field_misses"]
        ],
    }

    # 2. Degraded blurred/rotated specimen(s) actually shipped in the benchmark
    blurred_docs: list[dict[str, Any]] = []
    pipeline_guard: dict[str, Any] = {
        "image_only_documents": 0,
        "auto_cleared": 0,
        "route": None,
        "grounded": None,
        "grounding_modes": [],
    }
    for case in cases:
        flagged = [d for d in case["documents"] if d.get("image_only") or d.get("blur_and_rotate")]
        if not flagged:
            continue
        for document in flagged:
            measured = _measure_document(root / document["path"], document)
            measured["case_id"] = case["case_id"]
            blurred_docs.append(measured)
        reviewed = inspect_case_documents(case, root, enable_ocr=True)
        verification_case, grounded = build_case_from_extractions(case, reviewed)
        _checks, route = evaluate_case(verification_case, quote_grounding_ok=grounded)
        pipeline_guard["image_only_documents"] += len(flagged)
        pipeline_guard["auto_cleared"] += int(route == CaseRoute.AUTO_CLEARED)
        pipeline_guard["route"] = route.value
        pipeline_guard["grounded"] = grounded
        pipeline_guard["grounding_modes"] = sorted({
            g["grounding_mode"]
            for item in reviewed
            if item["metadata"]["ocr_applied"] or not item["metadata"]["has_text_layer"]
            for g in item["grounded_fields"]
        })
        pipeline_guard["ocr_applied"] = any(
            item["metadata"]["ocr_applied"] for item in reviewed
        )
    blur_hits = sum(d["field_hits"] for d in blurred_docs)
    blur_total = sum(d["field_total"] for d in blurred_docs)
    blur_conf = [d["ocr_confidence"] for d in blurred_docs if d["ocr_confidence"] is not None]
    result["blurred_specimen"] = {
        "documents": len(blurred_docs),
        "mean_cer": round(sum(d["cer"] for d in blurred_docs) / len(blurred_docs), 4) if blurred_docs else None,
        "field_accuracy": round(blur_hits / blur_total, 4) if blur_total else None,
        "field_hits": blur_hits,
        "field_total": blur_total,
        "routing_accuracy": round(sum(d["routing_ok"] for d in blurred_docs) / len(blurred_docs), 4) if blurred_docs else None,
        "mean_confidence": round(sum(blur_conf) / len(blur_conf), 1) if blur_conf else None,
        "details": [
            {k: d[k] for k in ("case_id", "filename", "doc_type", "routed_type", "has_text_layer",
                               "ocr_applied", "ocr_confidence", "cer", "field_hits", "field_total", "field_misses")}
            for d in blurred_docs
        ],
    }
    result["pipeline_guard"] = pipeline_guard

    # 3. Full clean case rendered image-only: OCR text may be perfect, still never auto-clears
    case = clean[0]
    with tempfile.TemporaryDirectory(prefix="kyc-ocr-guard-") as tmp:
        tmp_root = Path(tmp)
        docs = []
        for index, document in enumerate(case["documents"]):
            title = document["doc_type"].replace("_", " ").title()
            out = tmp_root / f"{index + 1}-{document['filename']}"
            render_specimen_pdf(out, title, document.get("text", []), image_only=True)
            docs.append({
                **document,
                "path": out.name,
                "image_only": True,
                "blur_and_rotate": False,
            })
        image_case = {**case, "documents": docs}
        reviewed = inspect_case_documents(image_case, tmp_root, enable_ocr=True)
        verification_case, grounded = build_case_from_extractions(image_case, reviewed)
        _checks, route = evaluate_case(verification_case, quote_grounding_ok=grounded)
        result["pipeline_guard"]["clean_case_all_image_only"] = {
            "case_id": case["case_id"],
            "documents": len(docs),
            "ocr_applied": all(item["metadata"]["ocr_applied"] for item in reviewed),
            "has_text_layer_any": any(item["metadata"]["has_text_layer"] for item in reviewed),
            "grounded": grounded,
            "route": route.value,
            "auto_cleared": route == CaseRoute.AUTO_CLEARED,
            "grounding_modes": sorted({
                g["grounding_mode"] for item in reviewed for g in item["grounded_fields"]
            }),
            "grounded_fields_total": sum(len(item["grounded_fields"]) for item in reviewed),
        }
    return result


def _engine_version() -> str | None:
    try:
        import pytesseract
        from kyc_assistant.pipeline.ocr import resolve_tesseract_cmd

        cmd = resolve_tesseract_cmd()
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
            return str(pytesseract.get_tesseract_version())
    except Exception:
        return None
    return None


def render_ocr_report(result: dict[str, Any]) -> str:
    lines = [
        "# KYC Assistant OCR Evaluation",
        "",
        f"- Generated: {result['generated_at']}",
        f"- Git commit: `{result.get('git_commit') or 'unknown'}`",
        f"- Engine: {result['engine']} {result.get('engine_version') or ''} "
        f"(binary: `{result.get('tesseract_cmd') or 'not found'}`)",
        "- Scope: separate Tesseract benchmark; NOT blended with the offline scripted gate.",
    ]
    if not result.get("ocr_available"):
        lines += ["", f"**OCR unavailable:** {result.get('error', 'unknown error')}"]
        return "\n".join(lines) + "\n"
    clean = result["clean_image_only"]
    blur = result["blurred_specimen"]
    guard = result["pipeline_guard"]
    lines += [
        "",
        "## Clean image-only renders (OCR upper bound)",
        "",
        f"- Cases sampled: {clean['cases']} clean controls; documents: {clean['documents']}",
        "",
        "| Metric | Measured |",
        "|---|---:|",
        f"| Character error rate (normalized Levenshtein) | {clean['mean_cer']:.2%} |"
        if clean["mean_cer"] is not None else "| Character error rate | n/a |",
        f"| Field extraction accuracy (exact normalized) | {clean['field_accuracy']:.1%} ({clean['field_hits']}/{clean['field_total']}) |"
        if clean["field_accuracy"] is not None else "| Field extraction accuracy | n/a |",
        f"| Routing accuracy | {clean['routing_accuracy']:.1%} |"
        if clean["routing_accuracy"] is not None else "| Routing accuracy | n/a |",
        f"| Mean OCR confidence | {clean['mean_confidence']} |" if clean["mean_confidence"] is not None else "| Mean OCR confidence | n/a |",
        f"| `has_text_layer` stayed false | {clean['all_text_layer_false']} |",
        "",
        "## Degraded blurred/rotated specimen(s)",
        "",
        f"- Documents measured: {blur['documents']}",
        "",
        "| Metric | Measured |",
        "|---|---:|",
        f"| Character error rate | {blur['mean_cer']:.2%} |" if blur["mean_cer"] is not None else "| Character error rate | n/a |",
        f"| Field extraction accuracy | {blur['field_accuracy']:.1%} ({blur['field_hits']}/{blur['field_total']}) |"
        if blur["field_accuracy"] is not None else "| Field extraction accuracy | n/a |",
        f"| Routing accuracy | {blur['routing_accuracy']:.1%} |" if blur["routing_accuracy"] is not None else "| Routing accuracy | n/a |",
        f"| Mean OCR confidence | {blur['mean_confidence']} |" if blur["mean_confidence"] is not None else "| Mean OCR confidence | n/a |",
        "",
        "## Pipeline guard (image-only documents never auto-clear)",
        "",
        f"- Benchmark image-only documents: {guard['image_only_documents']}; route: `{guard.get('route')}`; "
        f"auto-cleared: {guard['auto_cleared']}; grounding modes observed: {guard.get('grounding_modes')}",
    ]
    full = guard.get("clean_case_all_image_only")
    if full:
        lines.append(
            f"- Clean case `{full['case_id']}` re-rendered as {full['documents']} image-only pages: "
            f"OCR applied on all={full['ocr_applied']}, route: `{full['route']}`, auto-cleared: {full['auto_cleared']}, "
            f"grounding modes={full.get('grounding_modes')} ({full.get('grounded_fields_total')} grounded fields)"
        )
    if clean.get("misses"):
        lines += ["", "### Clean-render field misses", *[f"- {m}" for m in clean["misses"]]]
    return "\n".join(lines) + "\n"
