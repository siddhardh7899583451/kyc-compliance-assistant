/* Fake Data Studio — custom synthetic KYC cases */

import { state, setRole } from "./state.js";
import { api, esc, fmtLabel } from "./api.js";
import { toast } from "./ui.js";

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

export async function initStudio() {
  loadCustomList();
  loadScenarioOptions();

  applicantTypeSelect.onchange = () => loadScenarioOptions();
  scenarioSelect.onchange = () => renderScenarioPreview();

  document.getElementById("genPackBtn").onclick = async () => {
    if (state.role !== "maker") { toast("Switch to Maker role to regenerate the seeded pack.", "error"); return; }
    const seed = parseInt(document.getElementById("studioSeed").value || "42", 10);
    if (!confirm(`Regenerate the seeded 60-case benchmark pack with seed ${seed}? This overwrites data/specimens/cases.json and reloads the in-memory pack. Benchmark counts are preserved.`)) return;
    try {
      const btn = document.getElementById("genPackBtn");
      btn.disabled = true;
      btn.textContent = "Generating…";
      await api("/v1/samples/generate", { method: "POST", body: JSON.stringify({ seed }) });
      await loadInitialFromStudio();
      toast("Seeded pack regenerated (deterministic, seed " + seed + ")", "success");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate Seeded Pack";
    }
  };

  document.getElementById("refreshCustomBtn").onclick = loadCustomList;
  document.getElementById("studioCancelBtn").onclick = cancelEdit;
  document.getElementById("studioCreateBtn").onclick = createCustomCase;
  document.getElementById("studioUpdateBtn").onclick = updateCustomCase;
  document.getElementById("studioDeleteBtn").onclick = deleteCustomCase;
  document.getElementById("studioEditBtn").onclick = () => editCreatedCase();
  document.getElementById("studioSubmitBtn").onclick = submitCreatedCase;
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
    toast("Failed to load scenario options: " + err.message, "error");
  }
}

function renderScenarioPreview() {
  const id = scenarioSelect.value;
  const meta = scenarioOptions.find((s) => s.id === id);
  if (!meta) { scenarioMeta.innerHTML = ""; return; }
  scenarioMeta.innerHTML = `
    <span class="pill brand">Expected route: ${esc(meta.route)}</span>
    <span class="pill ${meta.corporate ? "brand" : "info"}">${meta.corporate ? "Corporate only" : "Individual"}</span>
    <span class="xs">${esc(meta.label)}</span>
  `;
}

async function loadCustomList() {
  try {
    const { data } = await api("/v1/custom-samples");
    state.customSamples = data;
    const list = document.getElementById("customList");
    if (!data.length) {
      list.innerHTML = `<div class="muted" style="padding:14px 4px;text-align:center">No custom samples yet. Create one below.</div>`;
      return;
    }
    list.innerHTML = data.map((s) => {
      const route = s.rendered?.expected_route || s.expected_route || "—";
      return `
      <div class="case-item" data-case-id="${esc(s.case_id)}">
        <div class="case-item-top">
          <span class="case-id">${esc(s.case_id)}</span>
          <span class="xs mono">${esc(fmtLabel(s.spec?.applicant_type || "—"))}</span>
        </div>
        <div class="case-meta">
          <span class="pill ${esc(route)}">${esc(fmtLabel(route))}</span>
          <span class="pill custom">CUSTOM</span>
        </div>
      </div>
    `;
    }).join("");
    list.querySelectorAll(".case-item").forEach((el) => {
      el.onclick = () => loadCustomForEdit(el.dataset.caseId);
    });
  } catch (err) {
    toast("Failed to load custom samples: " + err.message, "error");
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
    toast("Failed to load custom sample: " + err.message, "error");
  }
}

function cancelEdit() {
  state.editingCaseId = null;
  studioForm.reset();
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
    toast(err.message, "error");
  } finally {
    document.getElementById("studioCreateBtn").disabled = false;
    document.getElementById("studioCreateBtn").textContent = "Create Custom Case";
  }
}

async function updateCustomCase() {
  if (state.role !== "maker") { toast("Switch to Maker role to edit custom samples.", "error"); return; }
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
    toast(err.message, "error");
  } finally {
    document.getElementById("studioUpdateBtn").disabled = false;
    document.getElementById("studioUpdateBtn").textContent = "Update Custom Case";
  }
}

async function deleteCustomCase() {
  if (state.role !== "maker") { toast("Switch to Maker role to delete custom samples.", "error"); return; }
  const caseId = document.getElementById("studioCaseId").value;
  if (!confirm(`Delete custom sample ${caseId}? This removes its rendered documents and cannot be undone.`)) return;
  try {
    await api(`/v1/custom-samples/${encodeURIComponent(caseId)}`, { method: "DELETE" });
    cancelEdit();
    await loadCustomList();
    toast("Custom sample deleted", "success");
  } catch (err) {
    toast(err.message, "error");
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
            <span class="pill mono">${esc((d.sha256 || "").slice(0, 16))}${d.sha256 ? "…" : "—"}</span>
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
    await import("./ui.js").then((m) => m.refreshCases());
  } catch (err) {
    toast(err.message, "error");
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
