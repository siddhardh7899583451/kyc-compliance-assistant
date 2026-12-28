# KYC Assistant Architecture

```text
fixtures/       Seeded SPECIMEN PDFs, labels, policy clauses, golden Q&A
pipeline/       PDF intake, rules-first routing, quote grounding, pure checks
llm/            Scripted reader + optional lazy LiteLLM adapter
rag/            Local BM25 retrieval, citation quote verification, abstention
db/             SQLite case state, version checks, append-only audit events
api/            FastAPI maker/checker endpoints and zero-build case desk
eval/           Offline scripted gate and Markdown report
```

The API demo submits a generated sample by `case_id`; it is not an arbitrary-document production onboarding endpoint. A valid sample PDF is re-read during submission and its extraction is returned alongside the case checks. The independent evaluation uses the labelled fixture facts and checks routing, hard-failure handling, retrieval, citations, and abstention.

No human data is included. OCR for image-only documents is intentionally unavailable without an installed OCR adapter; these cases cannot auto-clear.
