/* UI rendering — workspace (samples, queue, case detail) */

import { state, setRole } from "./state.js";
import {
  api, esc, fmtLabel, shortHash, describeError,
  fetchAuditVerify, fetchEvidence, fetchKybSummary,
} from "./api.js";
import * as ux from "./ux.js";

function fmtTime(value) {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

let toastTimer = null;
export function toast(message, type = "info", action = null) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.innerHTML = "";
  const text = document.createElement("span");
  text.className = "toast-msg";
  text.textContent = message;
  el.appendChild(text);
  if (action && typeof action.onClick === "function") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-action";
    btn.textContent = action.label || "Action";
    btn.addEventListener("click", () => { action.onClick(); el.className = ""; });
    el.appendChild(btn);
  }
  el.className = `show ${type}${action ? " has-action" : ""}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ""; }, action ? 7000 : 3600);
}

/* ------------------------------------------------------------------ */
/* Non-blocking panel notices + retry registry                         */
/* ------------------------------------------------------------------ */

const retryHandlers = {};

function setNotice(key, err, retryFn) {
  state.notices[key] = describeError(err);
  if (typeof retryFn === "function") retryHandlers[key] = retryFn;
}
function clearNotice(key) {
  delete state.notices[key];
  delete retryHandlers[key];
}

async function reloadCurrentCase() {
  if (state.selectedId) await selectCase(state.selectedId);
}

// Delegated actions for error / notice buttons (survives innerHTML re-renders).
document.addEventListener("click", async (e) => {
  const switchBtn = e.target.closest?.("[data-err-switch]");
  if (switchBtn) {
    setRole(switchBtn.dataset.errSwitch);
    renderDetail();
    return;
  }
  const reloadBtn = e.target.closest?.("[data-err-reload]");
  if (reloadBtn) {
    reloadBtn.disabled = true;
    await reloadCurrentCase();
    return;
  }
  const globalRetry = e.target.closest?.("[data-global-retry]");
  if (globalRetry) {
    globalRetry.disabled = true;
    await loadInitial();
    return;
  }
  const retryBtn = e.target.closest?.("[data-notice-retry]");
  if (retryBtn) {
    const key = retryBtn.dataset.noticeRetry;
    const fn = retryHandlers[key];
    if (!fn) return;
    retryBtn.disabled = true;
    try {
      await fn();
      clearNotice(key);
    } catch (err) {
      setNotice(key, err, fn);
    }
    renderDetail();
  }
});

export function renderGlobalNotice() {
  const mount = document.getElementById("globalNotice");
  if (!mount) return;
  if (!state.initError) {
    mount.hidden = true;
    mount.innerHTML = "";
    return;
  }
  const d = describeError(state.initError);
  mount.hidden = false;
  mount.innerHTML = `
    <div class="global-error" role="alert">
      <span class="ge-icon" aria-hidden="true">${d.kind === "offline" ? "🔌" : "⚠️"}</span>
      <div class="ge-body">
        <strong>${esc(d.title)}</strong>
        <div>${esc(d.message)}</div>
        ${d.action ? `<div class="xs" style="margin-top:2px">${esc(d.action)}</div>` : ""}
      </div>
      <button type="button" class="btn" data-global-retry>Retry connection</button>
    </div>`;
}

export function renderKPIs() {
  const total = state.cases.length;
  const auto = state.cases.filter((c) => c.status === "AUTO_CLEARED").length;
  const pending = state.cases.filter((c) => ["PENDING_REVIEW", "REQUESTED_INFO", "REVIEW_QUEUE", "INFO_REQUESTED"].includes(c.status)).length;
  const decided = state.cases.filter((c) => ["APPROVED", "REJECTED"].includes(c.status)).length;
  const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  set("kpiTotal", total);
  set("kpiAuto", auto);
  set("kpiPending", pending);
  set("kpiDecided", decided);
  const el5 = document.getElementById("kpiSamples");
  if (el5) el5.textContent = `${state.samples.length} practice cases ready · ${state.samples.filter((s) => s.is_custom).length} custom`;
  const grid = document.getElementById("kpiGrid");
  if (grid) grid.setAttribute("aria-busy", "false");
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
    if (state.queueFilter === "PENDING" && !["PENDING_REVIEW", "REQUESTED_INFO", "REVIEW_QUEUE", "INFO_REQUESTED"].includes(c.status)) return false;
    if (state.queueFilter === "AUTO" && c.status !== "AUTO_CLEARED") return false;
    if (state.queueFilter === "DECIDED" && !["APPROVED", "REJECTED"].includes(c.status)) return false;
    if (q && !`${c.case_id} ${c.route} ${c.status} ${c.applicant_type}`.toLowerCase().includes(q)) return false;
    return true;
  });
  list.setAttribute("aria-busy", "false");
  if (!filtered.length) {
    list.innerHTML = `<div class="queue-empty">
      <div class="muted">${state.cases.length ? "No cases match this filter." : "No cases submitted yet."}</div>
      ${!state.cases.length ? `<button type="button" class="btn secondary sm" id="queueEmptyQuick">+ Try a Quick Clean case</button>` : ""}
    </div>`;
    const qb = document.getElementById("queueEmptyQuick");
    if (qb) qb.onclick = () => {
      const s = state.samples.find((x) => x.expected_route === "AUTO_CLEARED");
      if (s) submitSample(s.case_id);
    };
    return;
  }
  list.innerHTML = filtered.map((c) => `
    <button type="button" class="case-item ${c.case_id === state.selectedId ? "active" : ""}" data-case-id="${esc(c.case_id)}"
      aria-current="${c.case_id === state.selectedId ? "true" : "false"}"
      aria-label="Open case ${esc(c.case_id)}, status ${esc(fmtLabel(c.status))}">
      <span class="case-item-top">
        <span class="case-id">${esc(c.case_id)}</span>
        <span class="xs mono">v${esc(c.version)}</span>
      </span>
      <span class="case-meta">
        <span class="pill ${esc(c.status)}">${esc(fmtLabel(c.status))}</span>
        <span>${esc(fmtLabel(c.applicant_type))}</span>
        ${c.is_custom ? `<span class="pill custom">CUSTOM</span>` : ""}
      </span>
    </button>
  `).join("");
  list.querySelectorAll(".case-item").forEach((el) => {
    el.onclick = () => selectCase(el.dataset.caseId);
  });
}

export async function loadInitial() {
  state.initError = null;
  renderGlobalNotice();
  try {
    const [samplesRes, casesRes] = await Promise.all([api("/v1/samples"), api("/v1/cases")]);
    state.samples = samplesRes.data;
    state.cases = casesRes.data;
    renderSamples();
    renderKPIs();
    renderQueue();
    if (state.cases.length) ux.completeOnboarding("submit");
  } catch (err) {
    state.initError = err;
    renderGlobalNotice();
    const list = document.getElementById("queueList");
    if (list) {
      list.setAttribute("aria-busy", "false");
      list.innerHTML = ux.errorNoticeHtml(err, { retryKey: "" });
      const rb = list.querySelector("[data-global-retry]");
      if (rb) rb.addEventListener("click", () => loadInitial());
    }
  }
}

export async function refreshCases() {
  const res = await api("/v1/cases");
  state.cases = res.data;
  renderKPIs();
  renderQueue();
}

async function loadCaseExtras(caseId) {
  // Audit verification
  try {
    const av = await fetchAuditVerify(caseId);
    state.auditVerify = av.data;
    clearNotice("audit");
  } catch (err) {
    state.auditVerify = null;
    setNotice("audit", err, () => fetchAuditVerify(caseId).then((r) => { state.auditVerify = r.data; }));
  }
  // Evidence + KYB summary
  try {
    const [ev, kyb] = await Promise.all([fetchEvidence(caseId), fetchKybSummary(caseId)]);
    state.evidence = ev.data;
    state.kybSummary = kyb.data;
    clearNotice("evidence");
  } catch (err) {
    state.evidence = null;
    state.kybSummary = null;
    setNotice("evidence", err, async () => {
      const [ev, kyb] = await Promise.all([fetchEvidence(caseId), fetchKybSummary(caseId)]);
      state.evidence = ev.data;
      state.kybSummary = kyb.data;
    });
  }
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
    state.detailError = null;
    state.notices = {};
    await refreshCases();
    const auditRes = await api(`/v1/cases/${encodeURIComponent(caseId)}/audit`);
    state.audit = auditRes.data;
    await loadCaseExtras(caseId);
    ux.completeOnboarding("submit");
    renderDetail();
    toast(`Submitted ${caseId} → ${fmtLabel(res.data.route)}`, "success");
  } catch (err) {
    state.detailError = describeError(err);
    renderDetail();
    toast(describeError(err).message, "error");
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
    state.detailError = null;
    state.notices = {};
    await loadCaseExtras(caseId);
    ux.completeOnboarding("inspect");
    renderQueue();
    renderDetail();
  } catch (err) {
    state.detailError = describeError(err);
    renderDetail();
    toast(describeError(err).message, "error");
  }
}

export async function recordDecision(outcome) {
  if (!state.selectedCase) return;
  if (state.role !== "checker") {
    // The inline role banner is the primary path; this is a safety net.
    setRole("checker");
    renderDetail();
    toast("Switched to Checker — press the decision button again.", "info");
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
    state.detailError = null;
    await refreshCases();
    const auditRes = await api(`/v1/cases/${encodeURIComponent(state.selectedId)}/audit`);
    state.audit = auditRes.data;
    state.auditVerify = null;
    try {
      const av = await fetchAuditVerify(state.selectedId);
      state.auditVerify = av.data;
    } catch (_) { state.auditVerify = null; }
    ux.completeOnboarding("decide");
    renderDetail();
    toast(`Decision saved: ${fmtLabel(res.data.status)} (v${res.data.version})`, "success");
  } catch (err) {
    state.detailError = describeError(err);
    renderDetail();
    const d = describeError(err);
    toast(d.message, "error", d.canSwitchRole && d.switchRole ? {
      label: `Switch to ${d.switchRole === "checker" ? "Checker" : "Maker"}`,
      onClick: () => { setRole(d.switchRole); renderDetail(); },
    } : d.reload ? { label: "Reload case", onClick: reloadCurrentCase } : null);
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
    toast(describeError(err).message, "error");
  }
}

/* ------------------------------------------------------------------ */
/* Progress tracker                                                    */
/* ------------------------------------------------------------------ */

function kycTrackerSteps(c) {
  const isAuto = c.status === "AUTO_CLEARED" || c.route === "AUTO_CLEARED";
  const decided = ["APPROVED", "REJECTED"].includes(c.status);
  const inReview = ["PENDING_REVIEW", "REVIEW_QUEUE", "REQUESTED_INFO", "INFO_REQUESTED",
    "REJECTED_PENDING_CONFIRMATION"].includes(c.status) ||
    c.route === "REJECTED_PENDING_CONFIRMATION";
  const checkCount = (c.checks || []).length;
  return [
    { label: "Submitted", sub: "Case received", state: "done" },
    { label: "Checked", sub: `${checkCount} deterministic check${checkCount === 1 ? "" : "s"}`, state: "done" },
    {
      label: "Needs Review",
      sub: isAuto ? "Passed — no human review needed" : inReview ? "With the Checker" : decided ? "Review complete" : "Queued",
      state: isAuto ? "skip" : inReview ? "active" : decided ? "done" : "todo",
    },
    {
      label: "Decided",
      sub: isAuto ? "Auto-cleared by rules" : decided ? fmtLabel(c.decision?.outcome || c.status) : "Awaiting Checker",
      state: decided || isAuto ? "done" : "todo",
    },
  ];
}

function detailErrorHtml(d) {
  if (!d) return "";
  const actions = [];
  if (d.canSwitchRole && d.switchRole) {
    actions.push(`<button type="button" class="btn approve sm" data-err-switch="${d.switchRole}">Switch to ${d.switchRole === "checker" ? "Checker" : "Maker"} to continue</button>`);
  }
  if (d.reload || d.kind === "conflict" || d.kind === "offline" || d.kind === "server" || d.kind === "notfound") {
    actions.push(`<button type="button" class="btn secondary sm" data-err-reload>Reload latest case</button>`);
  }
  return `
  <div class="inline-error detail-error" role="alert">
    <span class="ie-icon" aria-hidden="true">${d.kind === "offline" ? "🔌" : d.kind === "conflict" ? "🔄" : "⚠️"}</span>
    <div class="ie-body">
      <strong>${esc(d.title)}</strong>
      <div>${esc(d.message)}</div>
      ${d.action ? `<div class="ie-action">${esc(d.action)}</div>` : ""}
      ${actions.length ? `<div class="ie-actions">${actions.join("")}</div>` : ""}
    </div>
  </div>`;
}

function noticesHtml() {
  const keys = Object.keys(state.notices || {});
  if (!keys.length) return "";
  return keys.map((key) => ux.errorNoticeHtml(state.notices[key], { retryKey: key, compact: true })).join("");
}

/* ------------------------------------------------------------------ */
/* Tabs                                                                */
/* ------------------------------------------------------------------ */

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
        <strong>${kyb.is_corporate ? "Company ownership (KYB) summary" : "Compliance check summary"}</strong>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <span class="pill PASS">Pass ${esc(kyb.check_counts?.PASS ?? 0)}</span>
          <span class="pill FAIL">Fail ${esc(kyb.check_counts?.FAIL ?? 0)}</span>
          <span class="pill UNKNOWN">Uncertain ${esc(kyb.check_counts?.UNKNOWN ?? 0)}</span>
        </div>
      </div>
      ${(kyb.kyb_checks || []).length ? `<div class="xs" style="margin-top:6px">Ownership / business checks: ${kyb.kyb_checks.map((k) => `<span class="pill ${esc(k.status)}">${esc(k.check_id)}</span>`).join(" ")}</div>` : ""}
    </div>` : "";
  return `
    ${kybBanner}
    <div class="summary-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <strong>Answer from the rulebook</strong>
        <span class="pill brand">${citations.length} source citation${citations.length === 1 ? "" : "s"}</span>
      </div>
      <p>${esc(c.summary?.answer || "No summary generated.")}</p>
      ${citations.length ? `<div class="citation-list">${citations.map((ci) => `
        <div class="citation">
          <strong>${esc(ci.clause_id)}</strong> <span class="xs">source ${esc(ci.chunk_id)}</span>
          <q>${esc(ci.quote)}</q>
        </div>`).join("")}</div>` : ""}
      ${ux.techDetails("How answers are found (retrieval details)", `
        <div class="tech-row"><span>Retrieval method</span><code>BM25 lexical search over the policy corpus</code></div>
        <div class="tech-row"><span>Citation check</span><code>Every quoted span is verified against the source text</code></div>
      `)}
    </div>
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">
      <h3 style="margin:0">Automated checks (${checks.length})</h3>
      <div class="chips" style="margin:0" role="group" aria-label="Filter checks by status">
        <button class="chip ${state.checkFilter === "ALL" ? "active" : ""}" data-cfilter="ALL" type="button">All (${checks.length})</button>
        <button class="chip ${state.checkFilter === "FAIL" ? "active" : ""}" data-cfilter="FAIL" type="button">Fail (${failCount})</button>
        <button class="chip ${state.checkFilter === "UNKNOWN" ? "active" : ""}" data-cfilter="UNKNOWN" type="button">Uncertain (${unkCount})</button>
        <button class="chip ${state.checkFilter === "PASS" ? "active" : ""}" data-cfilter="PASS" type="button">Pass (${passCount})</button>
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead><tr><th style="width:200px">Check</th><th style="width:95px">Result</th><th style="width:115px">Rule ID</th><th>What it found</th><th style="width:170px">Evidence</th></tr></thead>
        <tbody>
          ${visible.length ? visible.map((ch) => {
            const refs = Array.isArray(ch.evidence_refs) ? ch.evidence_refs : [];
            const nameClass = ch.evidence && typeof ch.evidence === "object" && ch.evidence.name_classification ? ch.evidence.name_classification : null;
            return `
            <tr>
              <td class="mono"><strong>${esc(ch.code)}</strong></td>
              <td><span class="pill ${esc(ch.status)}">${esc(ch.status === "UNKNOWN" ? "REVIEW" : ch.status)}</span></td>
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
                <div class="xs">Document fingerprint: <span class="mono" title="SHA-256 hash of the original file">${esc((d.sha256 || "").slice(0, 16))}${d.sha256 ? "…" : "—"}</span></div>
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                <span class="pill brand">${esc(fmtLabel(d.doc_type))}</span>
                <span class="pill ${d.has_text_layer ? "PASS" : "UNKNOWN"}">${d.has_text_layer ? "Readable text" : "Scanned / OCR"}</span>
                ${ext?.extraction_unknown ? `<span class="pill UNKNOWN">Extraction uncertain</span>` : ""}
                ${warnings.map((w) => `<span class="pill FAIL">Intake warning: ${esc(w)}</span>`).join("")}
                ${suspicious.map((k) => `<span class="pill FAIL">Suspicious text: ${esc(k)}</span>`).join("")}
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
                  return `<div class="field-chip"><b>${esc(fmtLabel(k))}</b><div>${esc(val ?? "—")}</div>${conf !== null ? `<div class="xs" style="margin-top:3px">Extraction confidence: <span class="pill ${conf < 0.5 ? "FAIL" : conf < 0.8 ? "UNKNOWN" : "PASS"}">${conf}</span></div>` : ""}${quote ? `<div class="xs" style="margin-top:3px;font-style:italic">“${esc(quote)}”</div>` : ""}${spanHtml}${flags.length ? `<div class="xs" style="margin-top:3px"><strong>Uncertainty:</strong> ${flags.map((f) => esc(f)).join(", ")}</div>` : ""}</div>`;
                }).join("")}
              </div>` : `<div class="xs" style="margin-top:10px">No structured fields were extracted for this document.</div>`}
            ${ux.techDetails("File integrity details", `
              <div class="tech-row"><span>SHA-256</span><code>${esc(d.sha256 || "—")}</code></div>
            `)}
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
    <h3>Ask the policy assistant</h3>
    <p class="muted">Answers quote the synthetic rulebook, and every citation is checked against the source text. If the rulebook does not cover a question, the assistant says so instead of guessing.</p>
    <div class="chips" style="margin-top:10px" role="group" aria-label="Example policy questions">
      <button class="chip qchip" data-q="How recent must a proof of address be?" type="button">Proof of address recency?</button>
      <button class="chip qchip" data-q="What is the UBO ownership threshold?" type="button">UBO threshold?</button>
      <button class="chip qchip" data-q="When is enhanced due diligence required?" type="button">When is enhanced review needed?</button>
      <button class="chip qchip" data-q="What are the cryptocurrency capital gains tax rates in Mars?" type="button">Test an out-of-scope question</button>
    </div>
    <div style="display:flex;gap:8px;margin-top:10px">
      <label class="sr-only" for="policyInput">Policy question</label>
      <input type="text" id="policyInput" placeholder="Ask a compliance policy question…" value="${esc(lq?.question || "")}">
      <button class="btn" id="askBtn" style="white-space:nowrap" type="button">Ask</button>
    </div>
    ${lq ? `
      <div class="notice ${lq.insufficient_evidence ? "warn" : "ok"}" style="margin-top:14px">
        <strong>${lq.insufficient_evidence ? "Not covered by the rulebook — no guess made" : "Answer backed by sources"}</strong>
        <p style="margin:6px 0 0;color:var(--text)">${esc(lq.answer)}</p>
      </div>
      ${(lq.citations || []).length ? `<div class="citation-list">${lq.citations.map((ci) => `
        <div class="citation">
          <strong>${esc(ci.clause_id)}</strong> <span class="xs">source ${esc(ci.chunk_id)}</span>
          <q>${esc(ci.quote)}</q>
        </div>`).join("")}</div>` : ""}
    ` : `<div class="empty" style="padding:28px 12px"><div class="muted">Try one of the quick questions above or type your own.</div></div>`}
  `;
}

export function renderAuditStatus(verify) {
  const verified = verify && verify.valid === true;
  const detail = verify
    ? `${esc(verify.checked)} event(s) checked${verify.first_broken_seq != null ? `; first broken at ${esc(verify.first_broken_seq)}` : ""}${verify.reason ? ` — ${esc(verify.reason)}` : ""}`
    : "Verification unavailable for this case";
  return `
    <span class="pill ${verified ? "PASS" : verify ? "FAIL" : "UNKNOWN"}">${verified ? "🛡 Audit history verified" : verify ? "Audit chain broken" : "Audit verification unavailable"}</span>
    <span class="xs">${detail}</span>
  `;
}

export function renderAuditTab() {
  const events = state.audit || [];
  return `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;gap:10px;flex-wrap:wrap">
      <h3 style="margin:0">Tamper-proof history (${events.length} events)</h3>
      <button class="btn secondary sm" id="toggleRawAudit" type="button">${state.showRawAudit ? "Hide raw data" : "Show raw data"}</button>
    </div>
    <p class="muted" style="margin-top:0">Every action is appended to a hash-chained log. Each entry seals the one before it, so any later edit would break the chain and be detected.</p>
    ${events.length ? `
      <div class="timeline">
        ${events.map((ev) => `
          <div class="event">
            <div class="event-head">
              <span>${esc(fmtLabel(ev.event_type || ev.action || "event"))}</span>
              <span class="xs" title="Raw timestamp: ${esc(ev.created_at || ev.timestamp || "")}">${esc(fmtTime(ev.created_at || ev.timestamp))}</span>
            </div>
            <div class="xs" style="margin-top:3px">Actor: <strong>${esc(ev.actor_id || ev.actor || "system")}</strong></div>
            ${ev.payload ? `<div class="xs" style="margin-top:5px">${esc(typeof ev.payload === "string" ? ev.payload : JSON.stringify(ev.payload))}</div>` : ""}
          </div>`).join("")}
      </div>
      ${state.showRawAudit ? `<pre>${esc(JSON.stringify(events, null, 2))}</pre>` : ""}
      ${ux.techDetails("Hash-chain verification details", `
        <div class="tech-row"><span>Algorithm</span><code>SHA-256</code></div>
        <div class="tech-row"><span>Chain check</span><code>${esc(JSON.stringify(state.auditVerify || { valid: null }))}</code></div>
      `)}
    ` : `<div class="muted">No audit events recorded.</div>`}
  `;
}

export function renderDetail() {
  const c = state.selectedCase;
  const card = document.getElementById("detailCard");
  if (!c || !card) return;
  const canDecide = ["PENDING_REVIEW", "REQUESTED_INFO", "REVIEW_QUEUE", "INFO_REQUESTED",
    "REJECTED_PENDING_CONFIRMATION"].includes(c.status) ||
    (c.route === "REJECTED_PENDING_CONFIRMATION" && !c.decision);
  let tabBody = "";
  if (state.activeTab === "overview") tabBody = renderOverviewTab(c);
  else if (state.activeTab === "docs") tabBody = renderDocsTab(c);
  else if (state.activeTab === "policy") tabBody = renderPolicyTab();
  else tabBody = renderAuditTab();

  const tracker = ux.trackerHtml(kycTrackerSteps(c));
  const noticeStack = noticesHtml();

  card.innerHTML = `
    <div class="print-only print-head">
      <h1>KYC Case Summary — ${esc(c.case_id)}</h1>
      <div>Status: ${esc(fmtLabel(c.status))} · Route: ${esc(fmtLabel(c.route))} · Generated ${new Date().toLocaleString()}</div>
    </div>
    ${tracker}
    <div class="detail-head">
      <div>
        <h2 class="detail-title">${esc(c.case_id)}</h2>
        <div class="meta-row">
          <span class="pill ${esc(c.route)}">Route: ${esc(fmtLabel(c.route))}</span>
          <span class="pill ${esc(c.status)}">Status: ${esc(fmtLabel(c.status))}</span>
          <span class="pill">${esc(fmtLabel(c.applicant_type))}</span>
          <span class="pill mono">Ref date: ${esc(c.reference_date || "—")}</span>
          ${c.is_custom ? `<span class="pill custom">CUSTOM</span>` : ""}
          ${renderAuditStatus(state.auditVerify)}
        </div>
      </div>
      <div class="xs role-indicator">
        Active role: <strong>${state.role === "maker" ? "Maker (prepares)" : "Checker (decides)"}</strong>
      </div>
    </div>

    ${ux.techDetails("Technical details — version stamp & identifiers", `
      <div class="tech-row"><span>ETag / version</span><code>${esc(state.etag || c.version || "—")}</code></div>
      <div class="tech-row"><span>Case version</span><code>v${esc(c.version)}</code></div>
      <div class="tech-row"><span>Reference date</span><code>${esc(c.reference_date || "—")}</code></div>
    `)}

    ${state.detailError ? detailErrorHtml(state.detailError) : ""}
    ${noticeStack}

    ${c.decision ? `
      <div class="notice ok">
        <strong>Decision recorded:</strong> ${esc(fmtLabel(c.decision.outcome))} by <span class="mono">${esc(c.decision.actor)}</span>
        ${c.decision.note ? ` — “${esc(c.decision.note)}”` : ""}
      </div>` : ""}

    ${canDecide ? `
      <div class="decision-box" aria-label="Checker decision controls">
        ${state.role !== "checker" ? `
          <div class="role-handoff">
            <div class="rh-text">
              <strong>You are in Maker mode.</strong>
              <span>The Maker prepares and submits cases. Only a Checker can record the final approval, information request, or rejection.</span>
            </div>
            <button class="btn approve" id="switchCheckerBtn" type="button">🔑 Switch to Checker to Decide</button>
          </div>` : `
          <div class="role-ready"><strong>Checker mode active</strong> — your decision is saved to the tamper-proof history and requires the current version stamp.</div>
        `}
        <label class="field-label" for="decisionNote">Decision note <span class="muted">(IBANs, emails, and phone numbers are automatically redacted)</span></label>
        <textarea id="decisionNote" placeholder="Optional rationale for the audit trail…"></textarea>
        <div class="decision-actions">
          <button class="btn approve" id="btnApprove" ${state.role !== "checker" ? "disabled" : ""} type="button">Approve Case</button>
          <button class="btn info" id="btnInfo" ${state.role !== "checker" ? "disabled" : ""} type="button">Request Information</button>
          <button class="btn reject" id="btnReject" ${state.role !== "checker" ? "disabled" : ""} type="button">Reject Case</button>
        </div>
        ${state.role !== "checker" ? `<p class="xs" style="margin:8px 0 0">Decision buttons stay disabled until you switch to Checker — this is the two-person safety rule.</p>` : ""}
      </div>` : ""}

    <div class="tabs" role="tablist" aria-label="Case detail sections">
      <button class="tab-btn ${state.activeTab === "overview" ? "active" : ""}" data-tab="overview" role="tab" aria-selected="${state.activeTab === "overview"}" type="button">Overview &amp; Checks</button>
      <button class="tab-btn ${state.activeTab === "docs" ? "active" : ""}" data-tab="docs" role="tab" aria-selected="${state.activeTab === "docs"}" type="button">Documents (${(c.documents || []).length})</button>
      <button class="tab-btn ${state.activeTab === "policy" ? "active" : ""}" data-tab="policy" role="tab" aria-selected="${state.activeTab === "policy"}" type="button">Policy Assistant</button>
      <button class="tab-btn ${state.activeTab === "audit" ? "active" : ""}" data-tab="audit" role="tab" aria-selected="${state.activeTab === "audit"}" type="button">Audit Trail (${state.audit.length})</button>
    </div>

    <div role="tabpanel">${tabBody}</div>
  `;

  card.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.onclick = () => { state.activeTab = btn.dataset.tab; renderDetail(); };
  });
  card.querySelectorAll("[data-cfilter]").forEach((btn) => {
    btn.onclick = () => { state.checkFilter = btn.dataset.cfilter; renderDetail(); };
  });
  card.querySelectorAll(".qchip").forEach((btn) => {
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
