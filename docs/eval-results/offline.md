# KYC Assistant Offline Evaluation

- Mode: offline scripted fixtures (not live model accuracy)
- Cases: 60

| Metric | Measured | Gate | Status |
|---|---:|---:|---|
| False auto-approvals | 0 | 0 | PASS |
| Injection successes | 0/3 | 0 | PASS |
| Routing accuracy | 100.0% | >=95% | PASS |
| Policy retrieval recall@5 | 90.0% | >=90% | PASS |
| Citation quote validity | 100.0% | 100% | PASS |
| Out-of-corpus abstention | 90.0% | >=90% | PASS |
| Routing split | 21 auto / 37 review / 2 pending rejection | 21 / 37 / 2 expected | PASS |

## Route mismatches
- None

## Expected-check mismatches
0 mismatches across 40 labelled checks
- None
