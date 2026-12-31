/* Fake Data Studio — custom synthetic KYC cases */

import { state, setRole } from "./state.js";
import { api, esc, fmtLabel, describeError } from "./api.js";
import { toast } from "./ui.js";
import * as ux from "./ux.js";

const scenarioSelect = document.getElementById("studioScenario");
const scenarioMeta = document.getElementById("studioScenarioMeta");
const applicantTypeSelect = document.getElementById("studioApplicantType");
const studioForm = document.getElementById("studioFormEl");
const studioDetail = document.getElementById("studioDetail");
const studioFormPanel = document.getElementById("studioForm");
const createdPanel = document.getElementById("studioCreated");
const createdMeta = document.getElementById("studioCreatedMeta");
const createdDocs = document.getElementById("studioCreatedDocs");

let scenarioOptions = [];

/* ------------------------------------------------------------------ */
/* Inline validation                                                    */
/* ------------------------------------------------------------------ */

const FIELD_IDS = [
  "studioName", "studioDob", "studioPassportExpiry", "studioAddress",
  "studioAddressDate", "studioIban", "studioBic", "studioOwnershipChain",
  "studioRegistryDate",
];

function setHint(fieldId, kind, message) {
  // Hint element IDs follow studio<Name>Hint; map explicitly for the few mismatches.
  const map = {
    studioName: "studioNameHint",
    studioDob: "studioDobHint",
    studioPassportExpiry: "studioPassportHint",
    studioAddress: "studioAddressHint",
    studioIban: "studioIbanHint",
    studioBic: "studioBicHint",
    studioOwnershipChain: "studioOwnershipHint",
  };
  const el = document.getElementById(map[fieldId] || `${fieldId}Hint`);
  const input = document.getElementById(fieldId);
  if (el) {
    el.className = `field-hint ${kind || ""}`.trim();
    el.textContent = message || "";
  }
  if (input) {
    input.classList.toggle("invalid", kind === "error");
    input.classList.toggle("valid", kind === "ok");
  }
}

function ibanValid(raw) {
  const iban = String(raw || "").replace(/\s+/g, "").toUpperCase();
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$/.test(iban)) return { ok: false, reason: "format" };
  const rearranged = iban.slice(4) + iban.slice(0, 4);
  const numeric = rearranged.replace(/[A-Z]/g, (ch) => String(ch.charCodeAt(0) - 55));
  let remainder = "";
  for (let i = 0; i < numeric.length; i += 7) {
    remainder = String((Number(remainder + numeric.slice(i, i + 7)) % 97));
  }
  return { ok: Number(remainder) === 1, iban };
}

function bicValid(raw) {
  const bic = String(raw || "").replace(/\s+/g, "").toUpperCase();
  return /^[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?$/.test(bic);
}

function parseChain(raw) {
  const chains = String(raw || "").replace(/\s/g, "").split(";").filter(Boolean);
  if (!chains.length) return { ok: false, reason: "required" };
  for (const chainText of chains) {
    const parts = chainText.split(",");
    for (const p of parts) {
      if (!/^\d+$/.test(p)) return { ok: false, reason: "number" };
      const n = Number(p);
      if (n <= 0 || n > 100) return { ok: false, reason: "range" };
    }
  }
  return { ok: true };
}

function ageFromIso(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const now = new Date();
  let age = now.getFullYear() - d.getFullYear();
  const m = now.getMonth() - d.getMonth();
  if (m < 0 || (m === 0 && now.getDate() < d.getDate())) age--;
  return age;
}

function validateForm({ silent = false } = {}) {
  const errors = [];
  const warnings = [];
  const val = (id) => (document.getElementById(id)?.value || "").trim();

  const name = val("studioName");
  if (name.length < 2) errors.push({ id: "studioName", msg: "Name must be at least 2 characters." });
  else setHint("studioName", "ok", "Looks good.");

  const address = val("studioAddress");
  if (address.length < 5) errors.push({ id: "studioAddress", msg: "Address must be at least 5 characters." });
  else setHint("studioAddress", "ok", "Looks good.");

  const dob = val("studioDob");
  if (!dob) errors.push({ id: "studioDob", msg: "Date of birth is required." });
  else {
    const age = ageFromIso(dob);
    if (age !== null && age < 18) warnings.push({ id: "studioDob", msg: `Age ${age}: under 18 will likely route to review (underage check).` });
    else if (age !== null && age > 120) errors.push({ id: "studioDob", msg: "Date of birth looks unrealistic." });
    else setHint("studioDob", "ok", "Valid date.");
  }

  const expiry = val("studioPassportExpiry");
  if (expiry) {
    if (dob && expiry < dob) errors.push({ id: "studioPassportExpiry", msg: "Passport expiry is before the date of birth." });
    else if (new Date(expiry) < new Date()) warnings.push({ id: "studioPassportExpiry", msg: "Passport appears expired — the document check will flag it." });
    else setHint("studioPassportExpiry", "ok", "Passport is within validity.");
  }

  const iban = val("studioIban");
  if (iban.length < 8) errors.push({ id: "studioIban", msg: "IBAN must be at least 8 characters." });
  else {
    const check = ibanValid(iban);
    if (!check.ok) warnings.push({ id: "studioIban", msg: "IBAN format/checksum looks invalid — the checker will flag it (useful for a reject test)." });
    else setHint("studioIban", "ok", "IBAN checksum valid.");
  }

  const bic = val("studioBic");
  if (bic.length < 8) errors.push({ id: "studioBic", msg: "BIC must be 8 or 11 characters." });
  else if (!bicValid(bic)) warnings.push({ id: "studioBic", msg: "BIC format looks unusual (expected e.g. WESTGB2L or WESTGB2LXXX)." });
  else setHint("studioBic", "ok", "BIC format valid.");

  const chain = val("studioOwnershipChain");
  if (applicantTypeSelect.value === "corporate") {
    const parsed = parseChain(chain);
    if (!parsed.ok) {
      const msg = parsed.reason === "required" ? "Ownership chain is required for corporate cases."
        : parsed.reason === "range" ? "Each percentage must be between 1 and 100."
        : "Use whole percentages separated by commas (e.g. 60,70).";
      errors.push({ id: "studioOwnershipChain", msg });
    } else setHint("studioOwnershipChain", "ok", "Ownership chain format valid.");
  }

  if (!silent) {
    // Surface warnings as hints too.
    warnings.forEach((w) => setHint(w.id, "warn", w.msg));
    errors.forEach((e) => setHint(e.id, "error", e.msg));
    renderValidationSummary(errors, warnings);
  }
  return { errors, warnings };
}

function renderValidationSummary(errors, warnings) {
  const box = document.getElementById("studioFormErrors");
  if (!box) return;
  if (!errors.length && !warnings.length) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  box.hidden = false;
  box.innerHTML = `
    ${errors.length ? `<div class="fes-errors"><strong>Please fix:</strong><ul>${errors.map((e) => `<li>${esc(e.msg)}</li>`).join("")}</ul></div>` : ""}
    ${warnings.length ? `<div class="fes-warn"><strong>Heads up (still allowed):</strong><ul>${warnings.map((w) => `<li>${esc(w.msg)}</li>`).join("")}</ul></div>` : ""}
  `;
}

function clearValidationSummary() {
  const box = document.getElementById("studioFormErrors");
  if (box) { box.hidden = true; box.innerHTML = ""; }
}

/* ------------------------------------------------------------------ */
/* Init                                                                */
/* ------------------------------------------------------------------ */

export async function initStudio() {
  loadCustomList();
  loadScenarioOptions();

  applicantTypeSelect.onchange = () => loadScenarioOptions();
  scenarioSelect.onchange = () => renderScenarioPreview();

  // Live validation
  FIELD_IDS.forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("input", () => validateForm());
    el.addEventListener("change", () => validateForm());
    el.addEventListener("blur", () => validateForm());
  });

  // Custom list search + filters
  const search = document.getElementById("customSearch");
  if (search) search.addEventListener("input", (e) => { state.customSearch = e.target.value; renderCustomList(); });
  document.getElementById("customFilters")?.querySelectorAll(".chip").forEach((btn) => {
    btn.onclick = () => {
      state.customTypeFilter = btn.dataset.cfilter;
      document.getElementById("customFilters").querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
      renderCustomList();
    };
  });

  document.getElementById("genPackBtn").onclick = generatePack;
  document.getElementById("refreshCustomBtn").onclick = loadCustomList;
  document.querySelectorAll(".js-new-case").forEach((b) => { b.onclick = openCreateForm; });
  document.getElementById("studioCancelBtn").onclick = cancelEdit;
  document.getElementById("studioCreateBtn").onclick = createCustomCase;
  document.getElementById("studioUpdateBtn").onclick = updateCustomCase;
  document.getElementById("studioDeleteBtn").onclick = deleteCustomCase;
  document.getElementById("studioEditBtn").onclick = () => editCreatedCase();
  document.getElementById("studioSubmitBtn").onclick = submitCreatedCase;
}

async function generatePack() {
  if (state.role !== "maker") { toast("Switch to Maker role to regenerate the seeded pack.", "error"); return; }
  const seed = parseInt(document.getElementById("studioSeed").value || "42", 10);
  const ok = await ux.confirmDialog({
    title: "Regenerate the 60-case benchmark pack?",
    message: `This deterministically rebuilds the frozen benchmark pack with seed ${seed}.`,
    details: `<ul class="confirm-list">
      <li>Overwrites <code>data/specimens/cases.json</code> and reloads the in-memory pack.</li>
      <li>The benchmark stays at <strong>60 cases (21 auto-cleared)</strong> for seed 42.</li>
      <li>Your custom samples and already-submitted cases in the local database are <strong>not deleted</strong>.</li>
    </ul>`,
    confirmText: "Overwrite & regenerate",
    danger: true,
  });
  if (!ok) return;
  try {
    const btn = document.getElementById("genPackBtn");
    btn.disabled = true;
    btn.textContent = "Generating…";
    await api("/v1/samples/generate", { method: "POST", body: JSON.stringify({ seed }) });
    await loadInitialFromStudio();
    toast("Seeded pack regenerated (deterministic, seed " + seed + ")", "success");
  } catch (err) {
    toast(describeError(err).message, "error");
  } finally {
    const btn = document.getElementById("genPackBtn");
    btn.disabled = false;
    btn.textContent = "Generate Seeded Pack";
  }
}

async function loadScenarioOptions() {
  try {
    const { data } = await api("/v1/custom-sample-options");
    scenarioOptions = data.scenarios;
    const corp = applicantTypeSelect.value === "corporate";
    const filtered = scenarioOptions.filter((s) => corp ? s.corporate : !s.corporate || s.id === "clean");
    scenarioSelect.innerHTML = filtered.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join("");
    scenarioSelect.value = filtered.length ? filtered[0].id : "";
    renderScenarioPreview();
  } catch (err) {
    toast("Failed to load scenario options: " + describeError(err).message, "error");
  }
}

function renderScenarioPreview() {
  const id = scenarioSelect.value;
  const meta = scenarioOptions.find((s) => s.id === id);
  if (!meta) { scenarioMeta.innerHTML = ""; return; }
  scenarioMeta.innerHTML = `
    <span class="pill brand">Expected route: ${esc(fmtLabel(meta.route))}</span>
    <span class="pill ${meta.corporate ? "brand" : "info"}">${meta.corporate ? "Corporate only" : "Individual"}</span>
    <span class="xs">${esc(meta.label)}</span>
  `;
}

/* ------------------------------------------------------------------ */
/* Custom list (search + filter)                                       */
/* ------------------------------------------------------------------ */

function filteredCustomSamples() {
  const q = (state.customSearch || "").trim().toLowerCase();
  return (state.customSamples || []).filter((s) => {
    const type = s.spec?.applicant_type || "individual";
    if (state.customTypeFilter && state.customTypeFilter !== "ALL" && type !== state.customTypeFilter) return false;
    if (q) {
      const route = s.rendered?.expected_route || s.expected_route || "";
      const hay = `${s.case_id} ${s.spec?.name || ""} ${type} ${route} ${s.spec?.label || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderCustomList() {
  const list = document.getElementById("customList");
  if (!list) return;
  const data = filteredCustomSamples();
  list.setAttribute("aria-busy", "false");
  if (!state.customSamples.length) {
    list.innerHTML = `<div class="muted" style="padding:14px 4px;text-align:center">No custom samples yet. Create one below.</div>`;
    return;
  }
  if (!data.length) {
    list.innerHTML = `<div class="muted" style="padding:14px 4px;text-align:center">No custom samples match your search or filter.</div>`;
    return;
  }
  list.innerHTML = data.map((s) => {
    const route = s.rendered?.expected_route || s.expected_route || "—";
    const type = s.spec?.applicant_type || "—";
    return `
    <button type="button" class="case-item" data-case-id="${esc(s.case_id)}" aria-label="Edit custom sample ${esc(s.case_id)}">
      <span class="case-item-top">
        <span class="case-id">${esc(s.case_id)}</span>
        <span class="xs mono">${esc(fmtLabel(type))}</span>
      </span>
      <span class="case-meta">
        <span class="pill ${esc(route)}">${esc(fmtLabel(route))}</span>
        <span class="pill custom">CUSTOM</span>
      </span>
    </button>`;
  }).join("");
  list.querySelectorAll(".case-item").forEach((el) => {
    el.onclick = () => loadCustomForEdit(el.dataset.caseId);
  });
}

async function loadCustomList() {
  const list = document.getElementById("customList");
  if (list) list.setAttribute("aria-busy", "true");
  try {
    const { data } = await api("/v1/custom-samples");
    state.customSamples = data;
    renderCustomList();
  } catch (err) {
    if (list) {
      list.setAttribute("aria-busy", "false");
      list.innerHTML = ux.errorNoticeHtml(err, { retryKey: "custom-list", compact: true });
      const rb = list.querySelector("[data-notice-retry]");
      if (rb) rb.addEventListener("click", () => loadCustomList());
    }
    toast("Failed to load custom samples: " + describeError(err).message, "error");
  }
}

async function loadCustomForEdit(caseId) {
  try {
    const { data } = await api(`/v1/custom-samples/${encodeURIComponent(caseId)}`);
    state.editingCaseId = caseId;
    const spec = data.spec || {};
    document.getElementById("studioCaseId").value = data.case_id;
    applicantTypeSelect.value = spec.applicant_type || "individual";
    await loadScenarioOptions();
    scenarioSelect.value = spec.scenario || "clean";
    renderScenarioPreview();
    document.getElementById("studioLabel").value = spec.label || "";
    document.getElementById("studioName").value = spec.name || "Alex Morgan";
    document.getElementById("studioDob").value = spec.date_of_birth || "1990-05-14";
    document.getElementById("studioPassportExpiry").value = spec.passport_expiry || "2031-04-12";
    document.getElementById("studioAddress").value = spec.address || "";
    document.getElementById("studioAddressDate").value = spec.address_date || "";
    document.getElementById("studioIban").value = spec.iban || "";
    document.getElementById("studioBic").value = spec.bic || "";
    document.getElementById("studioCompanyStatus").value = spec.company_status || "ACTIVE";
    document.getElementById("studioIsDirector").value = String(spec.is_director !== false);
    document.getElementById("studioOwnershipChain").value = spec.ownership_chain || "60,70";
    document.getElementById("studioRegistryDate").value = spec.registry_date || "";
    clearValidationSummary();

    studioDetail.style.display = "none";
    studioFormPanel.style.display = "block";
    createdPanel.style.display = "none";
    document.getElementById("studioFormTitle").textContent = "Edit Custom Case";
    document.getElementById("studioCreateBtn").style.display = "none";
    document.getElementById("studioUpdateBtn").style.display = "inline-flex";
    document.getElementById("studioDeleteBtn").style.display = "inline-flex";
    document.getElementById("studioCancelBtn").style.display = "inline-flex";
    window.scrollTo({ top: studioFormPanel.offsetTop, behavior: "smooth" });
  } catch (err) {
    toast("Failed to load custom sample: " + describeError(err).message, "error");
  }
}

function openCreateForm() {
  state.editingCaseId = null;
  studioForm.reset();
  applicantTypeSelect.value = "individual";
  clearValidationSummary();
  loadScenarioOptions();
  studioDetail.style.display = "none";
  createdPanel.style.display = "none";
  studioFormPanel.style.display = "block";
  document.getElementById("studioFormTitle").textContent = "Create Custom Case";
  document.getElementById("studioCreateBtn").style.display = "inline-flex";
  document.getElementById("studioUpdateBtn").style.display = "none";
  document.getElementById("studioDeleteBtn").style.display = "none";
  document.getElementById("studioCancelBtn").style.display = "inline-flex";
  window.scrollTo({ top: studioFormPanel.offsetTop - 12, behavior: "smooth" });
}

function cancelEdit() {
  state.editingCaseId = null;
  studioForm.reset();
  clearValidationSummary();
  studioDetail.style.display = "block";
  studioFormPanel.style.display = "none";
  createdPanel.style.display = "none";
  document.getElementById("studioFormTitle").textContent = "Create Custom Case";
  document.getElementById("studioCreateBtn").style.display = "inline-flex";
  document.getElementById("studioUpdateBtn").style.display = "none";
  document.getElementById("studioDeleteBtn").style.display = "none";
  document.getElementById("studioCancelBtn").style.display = "none";
}

function getFormSpec() {
  return {
    applicant_type: applicantTypeSelect.value,
    scenario: scenarioSelect.value,
    label: document.getElementById("studioLabel").value,
    name: document.getElementById("studioName").value,
    date_of_birth: document.getElementById("studioDob").value,
    passport_expiry: document.getElementById("studioPassportExpiry").value,
    address: document.getElementById("studioAddress").value,
    address_date: document.getElementById("studioAddressDate").value,
    iban: document.getElementById("studioIban").value,
    bic: document.getElementById("studioBic").value,
    company_status: document.getElementById("studioCompanyStatus").value,
    is_director: document.getElementById("studioIsDirector").value === "true",
    ownership_chain: document.getElementById("studioOwnershipChain").value,
    registry_date: document.getElementById("studioRegistryDate").value,
  };
}

async function createCustomCase() {
  if (state.role !== "maker") { toast("Switch to Maker role to create custom samples.", "error"); return; }
  const { errors } = validateForm();
  if (errors.length) {
    toast("Please fix the highlighted fields before creating the case.", "error");
    document.getElementById(errors[0].id)?.focus();
    return;
  }
  const spec = getFormSpec();
  try {
    const btn = document.getElementById("studioCreateBtn");
    btn.disabled = true;
    btn.textContent = "Creating…";
    const { data } = await api("/v1/custom-samples", { method: "POST", body: JSON.stringify({ spec }) });
    state.createdCase = data;
    showCreated(data);
    await loadCustomList();
    toast(`Custom case ${data.case_id} created (${fmtLabel(data.rendered.expected_route)})`, "success");
  } catch (err) {
    const d = describeError(err);
    toast(d.message, "error");
    if (d.fieldErrors?.length) {
      d.fieldErrors.forEach((fe) => {
        const map = { date_of_birth: "studioDob", passport_expiry: "studioPassportExpiry", address_date: "studioAddressDate", registry_date: "studioRegistryDate", ownership_chain: "studioOwnershipChain", iban: "studioIban", bic: "studioBic", name: "studioName", address: "studioAddress" };
        const id = map[fe.field];
        if (id) setHint(id, "error", fe.message);
      });
    }
  } finally {
    document.getElementById("studioCreateBtn").disabled = false;
    document.getElementById("studioCreateBtn").textContent = "Create Custom Case";
  }
}

async function updateCustomCase() {
  if (state.role !== "maker") { toast("Switch to Maker role to edit custom samples.", "error"); return; }
  const { errors } = validateForm();
  if (errors.length) {
    toast("Please fix the highlighted fields before saving.", "error");
    document.getElementById(errors[0].id)?.focus();
    return;
  }
  const caseId = document.getElementById("studioCaseId").value;
  const spec = getFormSpec();
  try {
    const btn = document.getElementById("studioUpdateBtn");
    btn.disabled = true;
    btn.textContent = "Updating…";
    const { data } = await api(`/v1/custom-samples/${encodeURIComponent(caseId)}`, {
      method: "PUT",
      body: JSON.stringify({ spec }),
    });
    state.createdCase = data;
    showCreated(data);
    await loadCustomList();
    toast(`Custom case ${data.case_id} updated`, "success");
  } catch (err) {
    toast(describeError(err).message, "error");
  } finally {
    document.getElementById("studioUpdateBtn").disabled = false;
    document.getElementById("studioUpdateBtn").textContent = "Update Custom Case";
  }
}

async function deleteCustomCase() {
  if (state.role !== "maker") { toast("Switch to Maker role to delete custom samples.", "error"); return; }
  const caseId = document.getElementById("studioCaseId").value;
  const ok = await ux.confirmDialog({
    title: `Delete ${caseId}?`,
    message: "This permanently removes this custom sample and its generated SPECIMEN documents from this laptop.",
    details: `<ul class="confirm-list">
      <li>The custom database record and <code>data/specimens/custom/${esc(caseId)}/</code> documents are deleted.</li>
      <li>The frozen 60-case benchmark pack is <strong>not</strong> affected.</li>
      <li>This cannot be undone. Cases already submitted for review may be blocked from deletion by the server.</li>
    </ul>`,
    confirmText: "Delete custom sample",
    danger: true,
  });
  if (!ok) return;
  try {
    await api(`/v1/custom-samples/${encodeURIComponent(caseId)}`, { method: "DELETE" });
    cancelEdit();
    await loadCustomList();
    toast("Custom sample deleted", "success");
  } catch (err) {
    toast(describeError(err).message, "error");
  }
}

function showCreated(data) {
  const spec = data.spec || {};
  const rendered = data.rendered || {};
  createdMeta.innerHTML = `
    <strong>${esc(data.case_id)}</strong> — ${esc(fmtLabel(spec.applicant_type))} · ${esc(fmtLabel(rendered.expected_route || "—"))}
    <span class="xs mono">• ${esc(data.created_at || "")}</span>
    <div class="xs" style="margin-top:4px">${esc(rendered.label || "")}</div>
  `;
  const docs = rendered.documents || [];
  createdDocs.innerHTML = `
    <h3 style="margin:8px 0 4px">Generated SPECIMEN documents (${docs.length})</h3>
    <div class="doc-grid">
      ${docs.map((d) => `
        <div class="studio-doc">
          <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">
            <div><strong class="mono">${esc(d.filename)}</strong><div class="xs mono">${esc(fmtLabel(d.doc_type))}</div></div>
            <span class="pill mono" title="SHA-256 fingerprint">${esc((d.sha256 || "").slice(0, 16))}${d.sha256 ? "…" : "—"}</span>
          </div>
          <div class="xs" style="margin-top:4px;color:var(--muted)">${esc(d.path || "")}</div>
        </div>
      `).join("")}
    </div>
  `;
  createdPanel.style.display = "block";
  window.scrollTo({ top: createdPanel.offsetTop, behavior: "smooth" });
}

function editCreatedCase() {
  if (!state.createdCase) return;
  loadCustomForEdit(state.createdCase.case_id);
}

async function submitCreatedCase() {
  if (!state.createdCase) return;
  if (state.role !== "maker") setRole("maker");
  try {
    const res = await api("/v1/cases", { method: "POST", body: JSON.stringify({ case_id: state.createdCase.case_id }) });
    state.selectedId = res.data.case_id;
    state.selectedCase = res.data;
    state.etag = res.etag;
    toast(`Submitted to review queue → ${fmtLabel(res.data.route)}`, "success");
    createdPanel.style.display = "none";
    studioDetail.style.display = "block";
    studioFormPanel.style.display = "none";
    const m = await import("./ui.js");
    await m.refreshCases();
    m.renderDetail();
    ux.goTab("workspace");
  } catch (err) {
    toast(describeError(err).message, "error");
  }
}

export async function loadInitialFromStudio() {
  const { data: samples } = await api("/v1/samples");
  const { data: cases } = await api("/v1/cases");
  state.samples = samples;
  state.cases = cases;
  const ui = await import("./ui.js");
  ui.renderSamples();
  ui.renderKPIs();
  ui.renderQueue();
}
