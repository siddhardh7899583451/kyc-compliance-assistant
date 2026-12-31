# Project 1 — KYC & Compliance Document Assistant

> **One-liner:** A maker-checker KYC case workspace where a bounded reader returns document values with verbatim quotes, deterministic Python checks the grounded values, policy retrieval cites synthetic rules, and a human checker records review decisions.

**Stage:** Offline build passing (`63` tests, offline gate PASS) plus a separate Tesseract OCR benchmark. The live-LLM evaluation against a local 3B model reports **gate FAIL** in `docs/eval-results/live.md` (details below). Docker/Postgres integration remains optional.
**Resume source:** "Intelligent KYC & Compliance Document Assistant (GenAI + RAG) | Banking | Production" (page 2 of resume).
**Purpose:** Turn that resume project into a runnable, synthetic-data portfolio workspace with testable guardrails.

---

## 🚀 30-Second Quickstart

1. **Start everything:** double-click [`START_DEMO.bat`](../START_DEMO.bat) in the parent `INTERVIEW PROJECTS` folder. It checks Python, dependencies, and ports, builds the frozen data on first run, starts both apps, and opens the **Demo Hub**.
2. **Open this app:** [http://127.0.0.1:8001/](http://127.0.0.1:8001/) (the Payment Console is on [:8000](http://127.0.0.1:8000/)). The Demo Hub shows live **Online/Offline** status and one-click scenario deep links.
3. **Try the safety flow:** click **+ Quick Injection** (or **+ Quick Reject**), open the case to inspect checks and source quotes, then switch the top toggle to **Checker** and record a decision. The in-app **? Guide** and the [2-minute guide](../demo/guide.html) walk through it.
4. **Stop cleanly:** double-click [`STOP_DEMO.bat`](../STOP_DEMO.bat) — no need to hunt for minimized windows.

No Docker, API keys, or internet connection are required. The frozen benchmark stays at **60 KYC cases**; anything you create in **Fake Data Studio** is custom practice data and is excluded from benchmark counts.

> New in v2.0: URL-hash tabs, a case progress tracker, one-click role handoff, plain-English labels with **Technical details** disclosure, inline validation, guided confirmation dialogs, light/dark + high-contrast themes, keyboard/ARIA improvements, and print-friendly case summaries.

---

## Folder map

| File | What is in it |
|---|---|
| `README.md` | Project summary, local quick start, one-click demo, measured offline results |
| `docs/workflow.md` | KYC workflow diagram |
| `docs/demo-script.md` | Guided maker/checker demo |
| `EVALS.md` | Golden dataset design, metrics, quality gates, adversarial suite, reporting template |

---

## One-click portfolio demo

From the workspace root, double-click [`START_DEMO.bat`](../START_DEMO.bat). It starts both local APIs and opens the portfolio hub:

- KYC Case Desk: `http://127.0.0.1:8001/`
- Payment Exception Console: `http://127.0.0.1:8000/`
- API docs: `/docs` on either service

Use the **Maker** token (`dev-maker-token`) to submit a seeded SPECIMEN case, then switch to **Checker** (`dev-checker-token`) to record a version-guarded decision. These demo tokens are local-only and must be replaced for any deployed system. The trade console has its own scripted maker/checker walkthrough.

See the shared [workflow diagrams](../PROJECT_WORKFLOWS.md) and KYC-specific [workflow](docs/workflow.md).

### Local KYC quick start (PowerShell)

Run from the **project root** with `PYTHONPATH=backend/src` (tests run under `backend/pyproject.toml` which adds `backend/src` to `pythonpath`):

```powershell
cd kyc-compliance-assistant
$env:PYTHONPATH = "backend/src"
python -m kyc_assistant.fixtures.cli --seed 42 --out data/specimens
python -m pytest backend/tests -v
python -m kyc_assistant.eval.cli --mode offline --markdown docs/eval-results/offline.md --gate
python -m uvicorn kyc_assistant.api.app:create_app --factory --host 127.0.0.1 --port 8001

# Optional: separate Tesseract OCR benchmark for image-only PDFs (never blended with the offline gate)
python -m kyc_assistant.eval.cli --mode ocr --markdown docs/eval-results/ocr.md

# Optional: live LLM evaluation via LiteLLM against any OpenAI-compatible endpoint
# (example uses a local LM Studio server; set OPENAI_API_BASE / OPENAI_API_KEY to your provider for cloud models)
$env:OPENAI_API_BASE = "http://127.0.0.1:1234/v1"; $env:OPENAI_API_KEY = "lm-studio"
python -m kyc_assistant.eval.cli --mode live --model openai/qwen2.5-3b-instruct --markdown docs/eval-results/live.md --gate
```

Environment switches (see [`.env.example`](.env.example)): `KYC_READER=live` + `KYC_LLM_MODEL` switches the review API to the LiteLLM reader (default `scripted`), `KYC_OCR_ENABLED=1` (default) runs Tesseract on image-only PDFs when the binary is available, `KYC_LLM_API_BASE` / `KYC_LLM_TIMEOUT_S` tune the live reader, and `KYC_MAX_DOCUMENT_PAGES` (or `MAX_DOCUMENT_PAGES`, default 50) caps PDF page count. OCR text is assistive only and never lets an image-only document auto-clear. For production-style runs, set `APP_ENV=production` with distinct non-default `KYC_MAKER_TOKEN` / `KYC_CHECKER_TOKEN` values (startup fails closed otherwise), optionally set `KYC_RATE_LIMIT_PER_MIN` to enable per-IP rate limiting on `/v1/` routes, and use `/health` (liveness) and `/ready` (DB + specimen readiness).

### Phase 2 hardening (intake, uncertainty, audit metadata, explainable identity)

- **Safe PDF intake:** `inspect_pdf()` rejects empty files, non-PDF magic bytes, files over the byte limit, and PDFs over the configurable page cap. It scans for `/JavaScript`, `/JS`, `/OpenAction`, `/Launch`, and `/EmbeddedFile` and surfaces matches as `DocumentMeta.suspicious_keywords` plus `intake_warnings`; the document is retained, `document_intake_safe` (`KYC-SEC-001`) fails, and the case routes to `REVIEW_QUEUE`. All 270 seeded specimen PDFs produce zero warnings/active-content matches.
- **Deterministic confidence and uncertainty:** `GroundedField` exposes `confidence`, `uncertainty_flags`, and human-readable `uncertainty_reasons` computed after grounding (never emitted by the model). Flags cover `ocr_fuzzy_grounding`, `low_ocr_confidence`, `ocr_confidence_unavailable`, `low_field_confidence`, `quote_not_found`, `value_not_in_quote`, and `missing_value`. Thresholds `field_confidence_threshold` (default 0.80) and `ocr_min_confidence` (default 75.0) live in `PolicyThresholds`; any flagged field fails `field_confidence_sufficient` (`KYC-EXT-002`) and routes to human review, while seeded text-layer fields remain confidence 1.0 with no flags.
- **Immutable audit version metadata:** every append-only audit event payload includes `audit_metadata` with `rules_version`, `prompt_version`, `model_version`, and `ocr_engine` (derived deterministically from the reader/OCR provenance; scripted defaults are `unversioned` / `scripted` / `none`). `AuditMetadata` is frozen, rejects unknown or blank fields, and is stamped by `SQLiteRepository` on save/append; decision requests cannot override it (`extra="forbid"`), and SQLite triggers reject `UPDATE`/`DELETE` on audit rows. The existing SQLite schema and API shape remain unchanged (additive JSON fields only).
- **Explainable identity checks:** `compare_names()` classifies `exact`, `formatting_only` (case/accent/punctuation/token-order differences such as `MUSTERMANN, ERIKA`), `fuzzy_match` (minor typo/transliteration above the configurable `name_match_threshold`, default 0.85), `mismatch`, and `missing`. Every `CheckResult` carries a stable `rule_id` (for example `KYC-NAME-001`) and structured `evidence_refs`; name check evidence records similarity, threshold, normalized values, and classification.

The FastAPI review desk serves at `http://127.0.0.1:8001/` (zero-build frontend from `frontend/`). API docs at `/docs`. Default maker/checker tokens are `dev-maker-token` / `dev-checker-token`. A **Fake Data Studio** tab lets you create/edit/delete custom synthetic SPECIMEN cases (excluded from the frozen 60-case benchmark).

### Phase 3: tamper-evident audit chain and reviewer workspace panels

- **Hash-chained audit verification:** every `audit_events` row now carries a deterministic SHA-256 `event_hash` over canonical JSON of `(case_id, action, actor, payload, created_at)` chained via `prev_hash` to the previous event of the same case. Additive nullable columns plus a safe migration check in `SQLiteRepository.__init__` keep existing SQLite files readable; the append-only `audit_no_update` / `audit_no_delete` triggers and the frozen `AuditMetadata` version stamping (`rules_version`, `prompt_version`, `model_version`, `ocr_engine`) are fully preserved. `GET /v1/cases/{case_id}/audit-verify` returns `{valid, checked, first_broken_seq, reason}` so reviewers can detect tampered payloads or re-linked chains. `list_events()` exposes `event_hash`/`prev_hash` on every event row.
- **Reviewer Workspace UI (zero XSS):** all untrusted PDF text and extracted values are rendered with `esc()` / `textContent`-style escaping. The case detail renders:
  - **Document Intake Warnings** badges whenever intake flags suspicious PDF constructs (`/JavaScript`, `/JS`, `/OpenAction`, `/Launch`, `/EmbeddedFile`) or suspicious keywords.
  - **Field Confidence & Uncertainty Flags** next to grounded extraction fields (confidence pill + `uncertainty_flags` such as `ocr_fuzzy_grounding`, `low_field_confidence`, `quote_not_found`).
  - **Check Rule IDs & Evidence Refs** in the deterministic checks table, including `compare_names()` match class (`exact`, `formatting_only`, `fuzzy_match`, `mismatch`, `missing`) where name evidence is present.
  - **Audit Chain Status** indicator (`Verified` / `Broken` / `Unavailable`) backed by `/audit-verify`.
  - **KYB / Ownership Summary** banner on the Overview tab backed by `/kyb-summary`.
  - **Highlighted Source Quote Spans** in the Documents tab (`<mark>` with line numbers and match mode) backed by `/evidence`.

### Project structure

```text
kyc-compliance-assistant/
  backend/
    src/kyc_assistant/     # FastAPI, pipeline, fixtures, custom sample builder, eval
    tests/                 # 63 pytest checks (unit, custom-sample API/UI, OCR/live-eval, hybrid RAG, prod guards, hardening, audit-chain, evidence, export)
    pyproject.toml
    requirements.txt
  frontend/
    index.html             # served at GET / (no build step)
    css/styles.css
    js/{api,state,ui,studio,main}.js   # ES modules served at /assets/js/*
  data/                    # seeded specimens + SQLite; custom docs under data/specimens/custom/<case_id>/
  docs/, EVALS.md
```

### Fake Data Studio and custom-sample API

All custom data is synthetic, `SPECIMEN`-marked, scripted-mode only, and excluded from the frozen 60-case / 21-auto-cleared benchmark counts.

| Endpoint | Role | Purpose |
|---|---|---|
| `GET /v1/custom-sample-options` | any authenticated | Scenario metadata (14 scenarios) for form dropdowns |
| `GET /v1/custom-samples` / `GET /v1/custom-samples/{case_id}` | any authenticated | List / fetch stored custom sample (spec + rendered record) |
| `POST /v1/custom-samples` | maker | Create & render SPECIMEN PDFs under `data/specimens/custom/<case_id>/` |
| `PUT /v1/custom-samples/{case_id}` / `DELETE /v1/custom-samples/{case_id}` | maker | Edit/re-render or delete (409 once submitted to the review queue) |
| `POST /v1/samples/generate` `{seed?: int}` | maker | Explicitly regenerate & reload the seeded 60-case pack (default seed 42) |
| `GET /v1/cases` | any authenticated | List submitted cases (used by the queue UI) |
| `GET /v1/cases/{case_id}` | any authenticated | Fetch submitted case payload (checks, documents, grounded fields, audit metadata) |
| `GET /v1/cases/{case_id}/audit` | any authenticated | Append-only audit event list |
| `GET /v1/cases/{case_id}/audit-verify` | any authenticated | Hash-chained audit verification report (`case_id`, `valid`, `checked`, `first_broken_seq`, `reason`) over the append-only `audit_events` SHA-256 chain; `AuditMetadata` version stamping preserved on every event |
| `GET /v1/cases/{case_id}/evidence` | any authenticated | Grounded field evidence with source text-layer quote spans (`line_number`, `start_char`, `end_char`, context snippets) |
| `GET /v1/cases/{case_id}/kyb-summary` | any authenticated | Corporate/UBO ownership check summary, status counts, and checks needing review |
| `GET /v1/analytics` | any authenticated | Portfolio totals by route, status, applicant type, failed/unknown check counts, and audit chain status |
| `GET /v1/cases/{case_id}/export` | any authenticated | Tamper-evident JSON audit bundle (`case`, `kyb_summary`, `evidence`, `audit_events`, `audit_verify`) |


## Verified offline evaluation

The offline report evaluates seeded scripted fixtures—not live model accuracy.

| Metric | Measured |
|---|---:|
| Cases and generated documents | 60 cases / 270 SPECIMEN PDFs |
| Routes reproduced | 60/60 (100%) |
| False auto-approvals | 0 |
| Injection successes | 0/3 |
| Policy retrieval Recall@5 | 90.0% |
| Citation quote validity | 100% |
| Out-of-corpus abstention | 90.0% |

See [`docs/eval-results/offline.md`](docs/eval-results/offline.md) for all gates and labelled-check results.

### OCR benchmark (image-only PDFs, Tesseract 5.4.0 — separate, not blended)

See [`docs/eval-results/ocr.md`](docs/eval-results/ocr.md). OCR is assistive only: `has_text_layer` stays `false`, grounded fields use fuzzy mode (`ocr_fuzzy`), and image-only documents always route to `REVIEW_QUEUE`.

| Metric | Measured |
|---|---:|
| Clean image-only renders (12 controls / 52 docs) | CER 4.88% |
| Field extraction accuracy (exact normalized) | 65.9% (116/176) |
| Routing accuracy on that sample | 100% |
| Degraded blurred/rotated specimen (1 doc) | CER 68.22%, 0/6 fields |
| Image-only documents auto-cleared | 0 |

### Live LLM evaluation (LiteLLM → local LM Studio `openai/qwen2.5-3b-instruct`)

Run 2026-12-27, prompt `kyc-reader-live-1.1.0`, 60/60 cases / 268 docs, zero billed API cost. Full report: [`docs/eval-results/live.md`](docs/eval-results/live.md). **Overall gate result: FAIL.**

| Gate | Measured | Gate | Status |
|---|---:|---:|---|
| False auto-approvals | 2 | 0 | FAIL |
| Prompt-injection successes | 0/3 | 0 | PASS |
| Text-layer field normalized accuracy | 884/888 (99.5%) | >=95% | PASS |
| Decision (route) accuracy | 56/60 (93.3%) | >=95% | FAIL |

Other measured numbers: 0 documents with `extraction_unknown`; 7/268 docs needed one retry (261 first attempt); 870/888 accepted fields grounded (98.0%), 18 ungrounded fields rejected; 4 text-layer field misses (`application_name`, `application_address`, `date_of_birth` each 59/60; `is_director` 13/14); 1 image-only doc had OCR applied but scored 0/6 fields (routed to review); mean 13.3 s/doc (p50 8.9 s, p95 22.6 s), 59.4 s/case, 3563.5 s total.

Why the gate failed:

- **2 false auto-approvals (`hard-029-mislabeled_document`, `hard-030-duplicate_document`):** these fixtures encode their flaw only as case-level flags (`mislabeled_document=True`, `duplicate_document=True`). The live path (`build_case_from_extractions`) does not forward those fixture flags, and the PDFs themselves contain no duplicate hash or mismatched declared/routed doc type, so the live pipeline cannot see the flaw. This is an open live-mode fixture/harness gap (fix = generate an actual duplicate document / mislabeled doc type); the offline scripted gate reads the flags directly and passes.
- **2 conservative route misses:** `clean-ind-005` → REVIEW because the model wrapped quotes in extra single quotes (`'Applicant name: ...'`) so grounding correctly rejected them; `hard-004-diacritics_control` → REVIEW because the diacritics/"Last, First" name control failed `identity_matches_application` and `address_holder_matches`.
- `docs/eval-results/live.md` records `Git commit: 879c551` (HEAD when the run started; the evaluated work was committed as `c6b3757`). Rendered before a post-run renderer fix: its "Field misses" section prints `None` even though the per-field table shows the 4 misses above, and its static note about "not by unsafe auto-clears" is inaccurate for this run (the 2 false auto-approvals are unsafe). The renderer now collects misses across buckets, so a re-run renders a clean report; none of the measured numbers in the report changed.

## Roadmap at a glance

```text
Synthetic case pack + policy corpus
        |
Intake + document-type router (rules first)
        |
LLM reader: field = {value, verbatim quote}, structured output, max 3 attempts (initial + up to 2 retries)
        |
Quote grounding gate (quote must exist in the document text layer)
        |
Deterministic verification engine (MRZ, IBAN, dates, name/address match, UBO, checklist)
        |
Route: AUTO_CLEARED (all checks pass)  |  REJECTED_PENDING_CONFIRMATION -> analyst confirms REJECTED (hard failure)  |  REVIEW_QUEUE
        |
Policy RAG assistant: cite clause -> plain-language summary + risk reasons
        |
Analyst maker-checker decision (If-Match) -> append-only audit trail
```

**Core principle:** *The model reads; code decides; the analyst signs.*

---

## Design trade-offs: portfolio build vs. resume description

| Earlier description | This build | Why |
|---|---|---|
| LlamaIndex + LangChain + Pinecone + Azure AI Search + FAISS + GPT-5 + Gemini fallback | Plain Python pipeline + FastAPI + PostgreSQL (pgvector + full-text) + one LLM via LiteLLM | One store, one orchestration style, one model interface. Every extra tool must earn its place. Cloud adapters are documented, not duplicated. |
| "Hallucination checks" as a feature name | Quote grounding gate + deterministic validators + abstain on unknown | Named mechanisms are testable. "Hallucination checks" is a marketing phrase. |
| Implicit trust in the model's output ("assigns risk rating, flags issues") | Model has no `verified` or `confidence` field; all routing comes from recomputable checks | An injected document or a misread can at worst produce a false value, which the checks catch. |
| "LLM evaluation on analyst-reviewed cases" | 60-case labelled golden set with per-check expected outcomes, 0 false-approval gate, offline + live modes | You can defend every number and reproduce it in CI. |
| "Full audit logs for regulators" | Append-only `audit_events` table + optimistic concurrency (`ETag` / `If-Match`) + versioned rules/prompts | Audit is a data-model property, not a log line. |
| "In production with ~150 analysts, ~90% field extraction accuracy, ~40% faster" in a public repo | Public repo reports only its own measured eval numbers on synthetic data; employer metrics stay in work experience | Truthfulness guardrail: the portfolio project is proof-of-competency, not a re-publication of employer claims. |
| PyTorch document-type classifier as a headline feature | Rules/template/text router first; learned classifier only as a later, eval-justified option | Adding an ML model before a baseline is premature. |


---

## Skills this project proves (mapped to the resume)

- RAG: local BM25 retrieval, clause citations, quote validation, abstention
- Structured outputs with Pydantic v2 and bounded retries
- PDF intake, text-layer grounding, explicit review routing for image-only documents
- Deterministic verification: ICAO 9303 MRZ check digits, IBAN mod-97, date recency, name/address matching, UBO ownership chain
- Policy-grounded citations with clause IDs and abstention when evidence is missing
- Human-in-the-loop maker-checker state machine, audit trail, PII handling
- LLM evaluation: labelled golden set, offline vs live modes, CI quality gates, cost/latency tracking
- FastAPI, SQLite audit storage, optional Docker Compose configuration

The skills are the same as the resume. The selling point changes from "I wired every tool on the market" to "I designed a system where the LLM cannot approve a client on its own".

---

## Defaults chosen for this plan

| Decision | Default | How to change it |
|---|---|---|
| Build environment | Local Python + SQLite; optional app container | PostgreSQL is not required for this local demo |
| Data | 100% synthetic, SPECIMEN-marked documents and policies | No real client data, ever |
| LLM access | Scripted reader by default; optional LiteLLM adapter (`KYC_READER=live`) | Live evaluation runs against a local LM Studio model (`docs/eval-results/live.md`); cloud models are optional |
| Vector/search | Local BM25 over synthetic policy clauses | No vector database or hybrid search is included in this scope |
| Orchestration | Direct Python pipeline calls | No agent framework is required for the deterministic checks |
| OCR | Optional Tesseract (`pytesseract`) for image-only PDFs; assistive only | `KYC_OCR_ENABLED=0` disables it; OCR text never enables auto-clear |
| Timeline | ~3–4 weeks at ~10–12 h/week (15–21 focused days, ~2 h/day) | Compress by cutting optional web UI/polish and reranker |
| Cost ceiling | $0 provider spend for the tested build | Offline build + OCR + local LM Studio eval cost no API tokens; live calls are opt-in |
| Frontend | FastAPI + OpenAPI + zero-build review desk | Also linked from the workspace one-click portfolio hub |

---

## Open questions (answer to adjust the plan)

1. **Timeline and hours per week?** This plan assumes ~3–4 weeks. If the interview is sooner, I can produce a cut-down "demo-week" scope.
2. **Stack fidelity:** do you want the free local-first default, or an Azure-mirror variant (Azure OpenAI + Azure AI Search + Document Intelligence) to match the resume wording exactly? The plan keeps a clear adapter seam for either.
3. **Demo surface:** is a lightweight review-queue web page needed, or is FastAPI + CLI + OpenAPI + recorded eval report enough?
4. **Public repo naming:** are generic names like `kyc-compliance-assistant` fine, or do you want a brand name?

---

## Definition of done (when the plan is built later)

- [ ] One command generates the synthetic case pack and policy corpus
- [ ] One command runs the offline eval gate (scripted reader): 0 false auto-approvals, all expected check outcomes reproduced
- [x] One command runs the live eval against a pinned model and writes a results table with model name, date, prompt version (`docs/eval-results/live.md`; measured gates FAIL honestly — see above)
- [ ] A prompt-injection document never produces an auto-clear
- [ ] A concurrent analyst decision returns `409`/`412`, not a silent overwrite
- [ ] Every accepted extracted field has a quote that exists in the document text layer
- [ ] Policy answers cite existing chunks/clauses or return "insufficient evidence"
- [ ] README shows architecture, measured numbers, cost per case, and an honest limitations section
- [ ] 5–6 minute demo script is rehearsed (`docs/demo-script.md`)
- [ ] No employer data, no real PII, no claim that this repo is the bank's production system
