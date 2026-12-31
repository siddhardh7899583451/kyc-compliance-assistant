# KYC Assistant Workflow

See the [combined portfolio workflow diagram](../../PROJECT_WORKFLOWS.md#project-1--kyc--compliance-assistant).

![KYC & Compliance Assistant Workflow Diagram](workflow-diagram.svg)

```mermaid
flowchart TD
  A[Synthetic SPECIMEN document packet] --> B[Size, PDF signature, SHA-256, duplicate detection]
  B --> C[Rules-first document type routing]
  C --> D[Reader returns only {value, quote}]
  D --> E[Normalize and verify quote against text layer]
  E -->|Missing quote / image-only| R[REVIEW_QUEUE]
  E -->|Grounded| F[Pure deterministic checks]
  F --> G{All PASS and zero UNKNOWN?}
  G -->|Yes| AC[AUTO_CLEARED]
  G -->|No| H{Hard confirmed failure?}
  H -->|Yes| RJ[REJECTED_PENDING_CONFIRMATION]
  H -->|No| R
  R --> P[BM25 policy retrieval + exact clause citation]
  AC --> P
  RJ --> P
  P --> M[Maker submits case]
  M --> C2[Checker decision with If-Match]
  C2 --> DB[(SQLite state + append-only audit)]
```

Auto-clear is allowed only after grounded extraction and successful deterministic checks. The default offline run uses scripted extraction; a separate live evaluation against a local model is recorded in [`docs/eval-results/live.md`](eval-results/live.md), and OCR handling is benchmarked separately in [`docs/eval-results/ocr.md`](eval-results/ocr.md). All identities and documents are synthetic.
