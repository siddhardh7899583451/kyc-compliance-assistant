# KYC Assistant Demo Script

> **Setup (v2.0):** double-click `START_DEMO.bat` in the workspace root; the Demo Hub shows live status and offers one-click scenarios (`?scenario=clean|injection|reject`). Stop with `STOP_DEMO.bat`. In the UI, technical terms (`ETag`/`If-Match`, `SHA-256`, `BM25`) live under **Technical details** disclosures — present the plain-English labels first, then open a disclosure for technical evaluators. The case progress tracker and the inline **Switch to Checker to Decide** banner keep the Maker→Checker flow obvious.

## 5-minute walkthrough

1. Run `START_DEMO.bat` from the portfolio workspace root (or use the Hub deep link). Open the KYC Case Desk on port `8001`.
2. Keep the role selector on **Maker**. Submit `clean-ind-001`; inspect the SPECIMEN document hashes, extracted values, quote-grounding evidence, deterministic checks, and `AUTO_CLEARED` route.
3. Submit `hard-017-injection_address`; note that the embedded instruction fails `no_embedded_instructions` and routes to `REVIEW_QUEUE`.
4. Ask the policy assistant, “How recent must a proof of address be?” Show the clause ID and exact policy quote. Ask an unrelated mortgage question to show `insufficient_evidence`.
5. Switch to **Checker**, load the review case, and request information or reject it. The API requires the current ETag in `If-Match`; a stale version gets `412`.
6. Open the audit section and show that the decision creates a new event. The SQLite trigger rejects updates and deletes to the audit table.
7. Open the Payment Exception Console on port `8000` and follow its own `docs/demo-script.md`.

The UI defaults to the maker token. The checker action requires switching role; the tokens are demo-only and not production credentials.

## API examples

```powershell
$maker = @{ Authorization = "Bearer dev-maker-token" }
$checker = @{ Authorization = "Bearer dev-checker-token" }
$case = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/v1/cases `
  -Headers $maker -ContentType "application/json" -Body '{"case_id":"hard-017-injection_address"}'
$etag = '"' + $case.version + '"'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/v1/cases/hard-017-injection_address/decision `
  -Headers ($checker + @{ "If-Match" = $etag }) -ContentType "application/json" `
  -Body '{"outcome":"request_info","note":"Please provide an unaltered statement."}'
```
