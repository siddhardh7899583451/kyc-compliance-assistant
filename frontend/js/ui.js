/* UI rendering — workspace (samples, queue, case detail) */

import { state, setRole } from "./state.js";
import { api, esc, fmtLabel, shortHash, fetchAuditVerify, fetchEvidence, fetchKybSummary } from "./api.js";

let toastTimer = null;
export function toast(msg, type = "info") {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `show ${type}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ""; }, 3600);
}

export function renderKPIs() {
  const total = state.cases.length;
  const auto = state.cases.filter((c) => c.status === "AUTO_CLEARED").length;
  const pending = state.cases.filter((c) => ["PENDING_REVIEW", "REQUESTED_INFO"].includes(c.status)).length;
  const decided = state.cases.filter((c) => ["APPROVED", "REJECTED"].includes(c.status)).length;
  const el = document.getElementById("kpiTotal"); if (el) el.textContent = total;
  const el2 = document.getElementById("kpiAuto"); if (el2) el2.textContent = auto;
  const el3 = document.getElementById("kpiPending"); if (el3) el3.textContent = pending;
  const el4 = document.getElementById("kpiDecided"); if (el4) el4.textContent = decided;
  const el5 = document.getElementById("kpiSamples"); if (el5) el5.textContent = `${state.samples.length} synthetic samples ready`;
}

export function renderSamples() {
  const select = document.getElementById("sampleSelect");
  if (!select) return;
  const filtered = state.sampleFilter === "ALL"
    ? state.samples
    : state.samples.filter((s) => s.expected_route === state.sampleFilter);
  select.innerHTML = filtered.map((s) =>
    `<option value="${esc(s.case_id)}">${esc(s.case_id)} · ${esc(fmtLabel(s.applicant_type))} (${esc(fmtLabel(s.expected_route))})${s.is_custom ? " — CUSTOM" : ""}</option>`
  ).join("") || `<option value="">No matching samples</option>`;
}

export function renderQueue() {
  const list = document.getElementById("queueList");
  if (!list) return;
  const q = state.queueSearch.trim().toLowerCase();
  const filtered = state.cases.filter((c) => {
    if (state.queueFilter === "PENDING" && !["PENDING_REVIEW", "REQUESTED_INFO"].includes(c.status)) return false;
    if (state.queueFilter === "AUTO" && c.status !== "AUTO_CLEARED") return false;
    if (state.queueFilter === "DECIDED" && !["APPROVED", "REJECTED"].includes(c.status)) return false;
    if (q && !`${c.case_id} ${c.route} ${c.status} ${c.applicant_type}`.toLowerCase().includes(q)) return false;
    return true;
  });
  if (!filtered.length) {
    list.innerHTML = `<div class="muted" style="padding:14px 4px;text-align:center">${state.cases.length ? "No cases match this filter." : "No cases submitted yet. Submit a sample above to begin."}</div>`;
    return;
  }
  list.innerHTML = filtered.map((c) => `
    <div class="case-item ${c.case_id === state.selectedId ? "active" : ""}" data-case-id="${esc(c.case_id)}">
      <div class="case-item-top">
        <span class="case-id">${esc(c.case_id)}</span>
        <span class="xs mono">v${esc(c.version)}</span>
      </div>
      <div class="case-meta">
        <span class="pill ${esc(c.status)}">${esc(fmtLabel(c.status))}</span>
        <span>${esc(fmtLabel(c.applicant_type))}</span>
        ${c.is_custom ? `<span class="pill custom">CUSTOM</span>` : ""}
      </div>
    </div>
  `).join("");
  list.querySelectorAll(".case-item").forEach((el) => {
    el.onclick = () => selectCase(el.dataset.caseId);
  });
}

export async function loadInitial() {
  try {
    const [samplesRes, casesRes] = await Promise.all([api("/v1/samples"), api("/v1/cases")]);
    state.samples = samplesRes.data;
    state.cases = casesRes.data;
    renderSamples();
    renderKPIs();
    renderQueue();
  } catch (err) {
    toast(err.message, "error");
  }
}

export async function refreshCases() {
  const res = await api("/v1/cases");
  state.cases = res.data;
  renderKPIs();
  renderQueue();
}

export async function submitSample(caseId) {
  if (!caseId) return;
  if (state.role !== "maker") setRole("maker");
  try {
    const res = await api("/v1/cases", { method: "POST", body: JSON.stringify({ case_id: caseId }) });
    state.selectedId = res.data.case_id;
    state.selectedCase = res.data;
    state.etag = res.etag;
    state.lastQuestion = null;
    state.auditVerify = null;
    await refreshCases();
    const auditRes = await api(`/v1/cases/${encodeURIComponent(caseId)}/audit`);
    state.audit = auditRes.data;
    try {
      const av = await fetchAuditVerify(caseId);
      state.auditVerify = av.data;
    } catch (_) {
      state.auditVerify = null;
    }
    try {
      const [ev, kyb] = await Promise.all([fetchEvidence(caseId), fetchKybSummary(caseId)]);
      state.evidence = ev.data;
      state.kybSummary = kyb.data;
    } catch (_) {
      state.evidence = null;
      state.kybSummary = null;
    }
    renderDetail();
    toast(`Submitted ${caseId} → ${fmtLabel(res.data.route)}`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

export async function selectCase(caseId) {
  try {
    const [caseRes, auditRes] = await Promise.all([
      api(`/v1/cases/${encodeURIComponent(caseId)}`),
      api(`/v1/cases/${encodeURIComponent(caseId)}/audit`),
    ]);
    state.selectedId = caseId;
    state.selectedCase = caseRes.data;
    state.etag = caseRes.etag;
    state.audit = auditRes.data;
    state.lastQuestion = null;
    state.auditVerify = null;
    try {
      const av = await fetchAuditVerify(caseId);
      state.auditVerify = av.data;
    } catch (_) {
      state.auditVerify = null;
    }
    try {
      const [ev, kyb] = await Promise.all([fetchEvidence(caseId), fetchKybSummary(caseId)]);
      state.evidence = ev.data;
      state.kybSummary = kyb.data;
    } catch (_) {
      state.evidence = null;
      state.kybSummary = null;
    }
    renderQueue();
    renderDetail();
  } catch (err) {
    toast(err.message, "error");
  }
}

export async function recordDecision(outcome) {
  if (!state.selectedCase) return;
  if (state.role !== "checker") {
    toast("Switch to Checker role to record a decision.", "error");
    return;
  }
  const note = (document.getElementById("decisionNote")?.value || "").trim() || `Checker recorded ${outcome}`;
  try {
    const res = await api(`/v1/cases/${encodeURIComponent(state.selectedId)}/decision`, {
      method: "POST",
      headers: { "If-Match": state.etag },
      body: JSON.stringify({ outcome, note }),
    });
    state.selectedCase = res.data;
    state.etag = res.etag;
    await refreshCases();
    const auditRes = await api(`/v1/cases/${encodeURIComponent(state.selectedId)}/audit`);
    state.audit = auditRes.data;
    state.auditVerify = null;
    try {
      const av = await fetchAuditVerify(state.selectedId);
      state.auditVerify = av.data;
    } catch (_) {
      state.auditVerify = null;
    }
    renderDetail();
    toast(`Decision saved: ${fmtLabel(res.data.status)} (v${res.data.version})`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

export async function askPolicy(questionText) {
  const q = (questionText ?? (document.getElementById("policyInput")?.value || "")).trim();
  if (!q || !state.selectedId) return;
  try {
    const res = await api(`/v1/cases/${encodeURIComponent(state.selectedId)}/questions`, {
      method: "POST",
      body: JSON.stringify({ question: q }),
    });
    state.lastQuestion = { question: q, ...res.data };
    renderDetail();
  } catch (err) {
    toast(err.message, "error");
  }
}

export function renderOverviewTab(c) {
  const citations = c.summary?.citations || [];
  const checks = c.checks || [];
  const passCount = checks.filter((x) => x.status === "PASS").length;
  const failCount = checks.filter((x) => x.status === "FAIL").length;
  const unkCount = checks.filter((x) => x.status === "UNKNOWN").length;
  const visible = state.checkFilter === "ALL" ? checks : checks.filter((x) => x.status === state.checkFilter);
  const kyb = state.kybSummary;
  const kybBanner = kyb ? `
    <div class="kyb-banner">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <strong>${kyb.is_corporate ? "Corporate KYB &amp; Ownership Summary" : "Compliance Check Summary"}</strong>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <span class="pill PASS">PASS: ${esc(kyb.check_counts?.PASS ?? 0)}</span>
          <span class="pill FAIL">FAIL: ${esc(kyb.check_counts?.FAIL ?? 0)}</span>
          <span class="pill UNKNOWN">UNKNOWN: ${esc(kyb.check_counts?.UNKNOWN ?? 0)}</span>
        </div>
      </div>
      ${(kyb.kyb_checks || []).length ? `<div class="xs" style="margin-top:6px">KYB/UBO checks: ${kyb.kyb_checks.map((k) => `<span class="pill ${esc(k.status)}">${esc(k.check_id)}</span>`).join(" ")}</div>` : ""}
    </div>` : "";
  return `
    ${kybBanner}
    <div class="summary-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <strong>Evidence-Based Summary</strong>
        <span class="pill brand">${citations.length} policy citation${citations.length === 1 ? "" : "s"}</span>
      </div>
      <p>${esc(c.summary?.answer || "No summary generated.")}</p>
      ${citations.length ? `<div class="citation-list">${citations.map((ci) => `
        <div class="citation">
          <strong>${esc(ci.clause_id)}</strong> <span class="xs">(${esc(ci.chunk_id)})</span>
          <q>${esc(ci.quote)}</q>
        </div>`).join("")}</div>` : ""}
    </div>
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">
      <h3 style="margin:0">Deterministic Checks (${checks.length})</h3>
      <div class="chips" style="margin:0">
        <button class="chip ${state.checkFilter === "ALL" ? "active" : ""}" data-cfilter="ALL">All (${checks.length})</button>
        <button class="chip ${state.checkFilter === "FAIL" ? "active" : ""}" data-cfilter="FAIL">Fail (${failCount})</button>
        <button class="chip ${state.checkFilter === "UNKNOWN" ? "active" : ""}" data-cfilter="UNKNOWN">Unknown (${unkCount})</button>
        <button class="chip ${state.checkFilter === "PASS" ? "active" : ""}" data-cfilter="PASS">Pass (${passCount})</button>
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead><tr><th style="width:200px">Check</th><th style="width:95px">Status</th><th style="width:115px">Rule ID</th><th>Details</th><th style="width:170px">Evidence Refs</th></tr></thead>
        <tbody>
          ${visible.length ? visible.map((ch) => {
            const refs = Array.isArray(ch.evidence_refs) ? ch.evidence_refs : [];
            const nameClass = ch.evidence && typeof ch.evidence === "object" && ch.evidence.name_classification ? ch.evidence.name_classification : null;
            return `
            <tr>
              <td class="mono"><strong>${esc(ch.code)}</strong></td>
              <td><span class="pill ${esc(ch.status)}">${esc(ch.status)}</span></td>
              <td class="xs mono">${esc(ch.rule_id || "—")}</td>
              <td>${esc(ch.message)}${nameClass ? `<div class="xs" style="margin-top:3px">Name match: <span class="pill mono">${esc(nameClass)}</span></div>` : ""}</td>
              <td class="xs mono">${refs.map((r) => esc(typeof r === "string" ? r : (r.ref || ""))).filter(Boolean).join(", ") || "—"}</td>
            </tr>`;
          }).join("") : `<tr><td colspan="5" class="muted">No checks match this filter.</td></tr>`}
        </tbody>
      </table>
    </div>
  `;
}

export function renderDocsTab(c) {
  const docs = c.documents || [];
  const reviews = c.document_review || [];
  if (!docs.length) return `<div class="muted">No documents attached to this case.</div>`;
  return `
    <div class="doc-grid">
      ${docs.map((d, idx) => {
        const rev = reviews.find((r) => r.filename === d.filename) || reviews[idx] || null;
        const ext = rev?.extraction || null;
        const grounded = rev?.grounded_fields || [];
        const byName = {};
        grounded.forEach((g) => { byName[g.field_name] = g; });
        const fields = ext?.fields || {};
        const fieldEntries = Object.entries(fields);
        const warnings = Array.isArray(d.intake_warnings) ? d.intake_warnings : [];
        const suspicious = Array.isArray(d.suspicious_keywords) ? d.suspicious_keywords : [];
        return `
          <div class="doc-card">
            <div class="doc-top">
              <div>
                <strong class="mono">${esc(d.filename)}</strong>
                <div class="xs">SHA-256: <span class="mono">${esc((d.sha256 || "").slice(0, 16))}${d.sha256 ? "…" : "—"}</span></div>
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                <span class="pill brand">${esc(fmtLabel(d.doc_type))}</span>
                <span class="pill ${d.has_text_layer ? "PASS" : "UNKNOWN"}">${d.has_text_layer ? "Text Layer" : "Image-Only / OCR"}</span>
                ${ext?.extraction_unknown ? `<span class="pill UNKNOWN">Extraction Unknown</span>` : ""}
                ${warnings.map((w) => `<span class="pill FAIL">Intake warning: ${esc(w)}</span>`).join("")}
                ${suspicious.map((k) => `<span class="pill FAIL">Suspicious keyword: ${esc(k)}</span>`).join("")}
              </div>
            </div>
            ${fieldEntries.length ? `
              <div class="field-grid">
                ${fieldEntries.map(([k, v]) => {
                  const g = byName[k];
                  const val = (v && typeof v === "object") ? (v.value ?? JSON.stringify(v)) : v;
                  const quote = (v && typeof v === "object" && v.quote) ? v.quote : null;
                  const conf = g && typeof g.confidence === "number" ? g.confidence : null;
                  const flags = Array.isArray(g?.uncertainty_flags) ? g.uncertainty_flags : [];
                  const evDoc = state.evidence?.documents?.[idx] || null;
                  const evField = (evDoc?.fields || []).find((f) => f.field_name === k) || null;
                  const span = evField?.span || null;
                  const spanHtml = span
                    ? `<div class="quote-span">${span.line_number ? `<div class="xs" style="margin-bottom:2px">Line ${esc(span.line_number)} · ${esc(span.match_mode)}</div>` : `<div class="xs" style="margin-bottom:2px">${esc(span.match_mode)} match</div>`}${esc(span.snippet_before)}<mark>${esc(span.snippet_match)}</mark>${esc(span.snippet_after)}</div>`
                    : "";
                  return `<div class="field-chip"><b>${esc(fmtLabel(k))}</b><div>${esc(val ?? "—")}</div>${conf !== null ? `<div class="xs" style="margin-top:3px">Confidence: <span class="pill ${conf < 0.5 ? "FAIL" : conf < 0.8 ? "UNKNOWN" : "PASS"}">${conf}</span></div>` : ""}${quote ? `<div class="xs" style="margin-top:3px;font-style:italic">“${esc(quote)}”</div>` : ""}${spanHtml}${flags.length ? `<div class="xs" style="margin-top:3px"><strong>Uncertainty:</strong> ${flags.map((f) => esc(f)).join(", ")}</div>` : ""}</div>`;
                }).join("")}
              </div>` : `<div class="xs" style="margin-top:10px">No structured field quotes extracted for this document.</div>`}
          </div>
        `;
      }).join("")}
    </div>
  `;
}

export function confidencePill(conf) {
  if (conf === null || conf === undefined) return `<span class="pill">—</span>`;
  return `<span class="pill ${conf < 0.5 ? "FAIL" : conf < 0.8 ? "UNKNOWN" : "PASS"}">${conf}</span>`;
}

export function renderPolicyTab() {
  const lq = state.lastQuestion;
  return `
    <h3>Ask the Policy Assistant</h3>
    <div class="muted">Answers are retrieved with BM25 and every citation quote is verified against the policy corpus.</div>
    <div class="chips" style="margin-top:10px">
      <button class="chip qchip" data-q="How recent must a proof of address be?">Proof of address recency?</button>
      <button class="chip qchip" data-q="What is the UBO ownership threshold?">UBO threshold?</button>
      <button class="chip qchip" data-q="When is enhanced due diligence required?">When is EDD required?</button>
      <button class="chip qchip" data-q="What are the cryptocurrency capital gains tax rates in Mars?">Test abstention (out-of-corpus)</button>
    </div>
    <div style="display:flex;gap:8px;margin-top:10px">
      <input type="text" id="policyInput" placeholder="Ask a KYC compliance policy question…" value="${esc(lq?.question || "")}">
      <button class="btn" id="askBtn" style="white-space:nowrap">Ask Policy</button>
    </div>
    ${lq ? `
      <div class="notice ${lq.insufficient_evidence ? "warn" : "ok"}" style="margin-top:14px">
        <strong>${lq.insufficient_evidence ? "Insufficient evidence — abstained" : "Grounded answer"}</strong>
        <p style="margin:6px 0 0;color:var(--text)">${esc(lq.answer)}</p>
      </div>
      ${(lq.citations || []).length ? `<div class="citation-list">${lq.citations.map((ci) => `
        <div class="citation">
          <strong>${esc(ci.clause_id)}</strong> <span class="xs">(${esc(ci.chunk_id)})</span>
          <q>${esc(ci.quote)}</q>
        </div>`).join("")}</div>` : ""}
    ` : `<div class="empty" style="padding:28px 12px"><div class="muted">Try one of the quick questions above or type your own.</div></div>`}
  `;
}

export function renderAuditStatus(verify) {
  const verified = verify && verify.valid === true;
  const detail = verify
    ? `${esc(verify.checked)} event(s) checked${verify.first_broken_seq != null ? `; first broken at ${esc(verify.first_broken_seq)}` : ""}${verify.reason ? ` — ${esc(verify.reason)}` : ""}`
    : "Audit verification unavailable for this case";
  return `
    <span class="pill ${verified ? "PASS" : verify ? "FAIL" : "UNKNOWN"}">${verified ? "Audit Chain: Verified" : verify ? "Audit Chain: Broken" : "Audit Chain: Unavailable"}</span>
    <span class="xs mono">${detail}</span>
  `;
}

export function renderAuditTab() {
  const events = state.audit || [];
  return `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
      <h3 style="margin:0">Append-Only Audit Trail (${events.length})</h3>
      <button class="btn secondary sm" id="toggleRawAudit">${state.showRawAudit ? "Hide raw JSON" : "Show raw JSON"}</button>
    </div>
    ${events.length ? `
      <div class="timeline">
        ${events.map((ev) => `
          <div class="event">
            <div class="event-head">
              <span>${esc(fmtLabel(ev.event_type || ev.action || "event"))}</span>
              <span class="xs mono">${esc(ev.created_at || ev.timestamp || "")}</span>
            </div>
            <div class="xs" style="margin-top:3px">Actor: <strong>${esc(ev.actor_id || ev.actor || "system")}</strong></div>
            ${ev.payload ? `<div class="xs" style="margin-top:5px">${esc(typeof ev.payload === "string" ? ev.payload : JSON.stringify(ev.payload))}</div>` : ""}
          </div>`).join("")}
      </div>
      ${state.showRawAudit ? `<pre>${esc(JSON.stringify(events, null, 2))}</pre>` : ""}
    ` : `<div class="muted">No audit events recorded.</div>`}
  `;
}

export function renderDetail() {
  const c = state.selectedCase;
  if (!c) return;
  const canDecide = ["PENDING_REVIEW", "REQUESTED_INFO"].includes(c.status);
  let tabBody = "";
  if (state.activeTab === "overview") tabBody = renderOverviewTab(c);
  else if (state.activeTab === "docs") tabBody = renderDocsTab(c);
  else if (state.activeTab === "policy") tabBody = renderPolicyTab();
  else tabBody = renderAuditTab();

  document.getElementById("detailCard").innerHTML = `
    <div class="detail-head">
      <div>
        <h2 class="detail-title">${esc(c.case_id)}</h2>
        <div class="meta-row">
          <span class="pill ${esc(c.route)}">Route: ${esc(fmtLabel(c.route))}</span>
          <span class="pill ${esc(c.status)}">Status: ${esc(fmtLabel(c.status))}</span>
          <span class="pill">${esc(fmtLabel(c.applicant_type))}</span>
          <span class="pill mono">Ref: ${esc(c.reference_date || "—")}</span>
          <span class="pill mono">ETag: ${esc(state.etag || c.version)}</span>
          ${c.is_custom ? `<span class="pill custom">CUSTOM</span>` : ""}
          ${renderAuditStatus(state.auditVerify)}
        </div>
      </div>
      <div class="xs" style="text-align:right">
        Active role: <strong>${state.role === "maker" ? "Maker" : "Checker"}</strong>
      </div>
    </div>

    ${c.decision ? `
      <div class="notice ok">
        <strong>Decision recorded:</strong> ${esc(fmtLabel(c.decision.outcome))} by <span class="mono">${esc(c.decision.actor)}</span>
        ${c.decision.note ? ` — “${esc(c.decision.note)}”` : ""}
      </div>` : ""}

    ${canDecide ? `
      <div class="decision-box">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <strong>Checker Decision Gate</strong>
          <span class="xs">${state.role === "checker" ? "Ready to record decision with If-Match ETag." : "Switch to Checker role in the top bar to decide."}</span>
        </div>
        <label class="field-label" for="decisionNote">Decision note (IBANs, emails, and phones are automatically redacted)</label>
        <textarea id="decisionNote" placeholder="Optional rationale for the audit trail…"></textarea>
        <div class="decision-actions">
          <button class="btn approve" id="btnApprove" ${state.role !== "checker" ? "disabled" : ""}>Approve Case</button>
          <button class="btn info" id="btnInfo" ${state.role !== "checker" ? "disabled" : ""}>Request Information</button>
          <button class="btn reject" id="btnReject" ${state.role !== "checker" ? "disabled" : ""}>Reject Case</button>
          ${state.role !== "checker" ? `<button class="btn secondary sm" id="switchCheckerBtn">Switch to Checker</button>` : ""}
        </div>
      </div>` : ""}

    <div class="tabs">
      <button class="tab-btn ${state.activeTab === "overview" ? "active" : ""}" data-tab="overview">Overview &amp; Checks</button>
      <button class="tab-btn ${state.activeTab === "docs" ? "active" : ""}" data-tab="docs">Documents (${(c.documents || []).length})</button>
      <button class="tab-btn ${state.activeTab === "policy" ? "active" : ""}" data-tab="policy">Policy Assistant</button>
      <button class="tab-btn ${state.activeTab === "audit" ? "active" : ""}" data-tab="audit">Audit Trail (${state.audit.length})</button>
    </div>

    <div>${tabBody}</div>
  `;

  document.getElementById("detailCard").querySelectorAll(".tab-btn").forEach((btn) => {
    btn.onclick = () => { state.activeTab = btn.dataset.tab; renderDetail(); };
  });
  document.getElementById("detailCard").querySelectorAll("[data-cfilter]").forEach((btn) => {
    btn.onclick = () => { state.checkFilter = btn.dataset.cfilter; renderDetail(); };
  });
  document.getElementById("detailCard").querySelectorAll(".qchip").forEach((btn) => {
    btn.onclick = () => askPolicy(btn.dataset.q);
  });
  const btnApprove = document.getElementById("btnApprove"); if (btnApprove) btnApprove.onclick = () => recordDecision("approve");
  const btnInfo = document.getElementById("btnInfo"); if (btnInfo) btnInfo.onclick = () => recordDecision("request_info");
  const btnReject = document.getElementById("btnReject"); if (btnReject) btnReject.onclick = () => recordDecision("reject");
  const switchCheckerBtn = document.getElementById("switchCheckerBtn"); if (switchCheckerBtn) switchCheckerBtn.onclick = () => { setRole("checker"); renderDetail(); };
  const askBtn = document.getElementById("askBtn"); if (askBtn) askBtn.onclick = () => askPolicy();
  const policyInput = document.getElementById("policyInput"); if (policyInput) policyInput.onkeydown = (e) => { if (e.key === "Enter") askPolicy(); };
  const toggleRawAudit = document.getElementById("toggleRawAudit"); if (toggleRawAudit) toggleRawAudit.onclick = () => { state.showRawAudit = !state.showRawAudit; renderDetail(); };
}
