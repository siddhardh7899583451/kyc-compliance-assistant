/* Main entry — wire modules and start the app */

import { state, setRole } from "./state.js";
import * as ui from "./ui.js";
import * as studio from "./studio.js";
import * as ux from "./ux.js";

window.appState = state;

function pickQuick(kind) {
  if (kind === "clean") return state.samples.find((x) => x.expected_route === "AUTO_CLEARED");
  if (kind === "injection") return state.samples.find((x) => x.case_id.includes("injection"));
  if (kind === "reject") return state.samples.find((x) => x.expected_route === "REJECTED_PENDING_CONFIRMATION");
  return null;
}

function runQuick(kind) {
  const s = pickQuick(kind);
  if (s) {
    ux.goTab("workspace");
    ui.submitSample(s.case_id);
  } else {
    ui.toast("The matching sample is not available yet. Wait for the pack to load.", "error");
  }
}

function wireGuideModal() {
  const guideModal = document.getElementById("guideModal");
  if (!guideModal) return;
  ux.wireModal({
    backdrop: guideModal,
    openButton: "guideBtn",
    closeButton: "guideCloseBtn",
  });
  const resetBtn = document.getElementById("resetOnboardingBtn");
  if (resetBtn) resetBtn.onclick = () => { ux.resetOnboarding(); ui.toast("Checklist reset", "success"); };
}

function applyTab(tab) {
  const studioPanel = document.getElementById("studioPanel");
  const primaryWorkspace = document.querySelector("main.shell > .workspace");
  const kpiGrid = document.getElementById("kpiGrid");
  if (!studioPanel) return;
  const inStudio = tab === "studio";
  studioPanel.style.display = inStudio ? "block" : "none";
  if (primaryWorkspace) primaryWorkspace.style.display = inStudio ? "none" : "";
  if (kpiGrid) kpiGrid.style.display = inStudio ? "none" : "";
  if (inStudio) window.scrollTo({ top: 0, behavior: "smooth" });
}

async function handleDeepLink() {
  const params = new URLSearchParams(window.location.search);
  const scenario = params.get("scenario");
  if (!scenario) return;
  // Wait until the sample pack is loaded (loadInitial runs in parallel below).
  for (let i = 0; i < 50 && !state.samples.length; i++) {
    await new Promise((r) => setTimeout(r, 100));
  }
  const map = { clean: "clean", injection: "injection", reject: "reject" };
  const kind = map[scenario];
  if (kind) {
    // Let the initial render settle, then launch the scenario.
    setTimeout(() => runQuick(kind), 250);
  }
}

async function init() {
  // --- v2 experience layer ---
  ux.initTheme();
  ux.initOnboarding({
    steps: [
      { id: "submit", label: "Submit a sample case (try “+ Quick Clean”)" },
      { id: "inspect", label: "Open a case and inspect checks & documents" },
      { id: "decide", label: "Switch to Checker and record a decision" },
    ],
  });
  ux.initTabs({ defaultTab: "workspace", onChange: applyTab });
  ux.initArrowNavigation();
  wireGuideModal();

  await ui.loadInitial();
  await studio.initStudio();

  // Role switch
  document.getElementById("roleMaker").onclick = () => { setRole("maker"); ui.renderDetail(); };
  document.getElementById("roleChecker").onclick = () => { setRole("checker"); ui.renderDetail(); };

  // Workspace listeners
  document.getElementById("submitBtn").onclick = () => ui.submitSample(document.getElementById("sampleSelect").value);
  document.getElementById("refreshBtn").onclick = () => ui.refreshCases().then(() => ui.toast("Queue refreshed")).catch((e) => ui.toast(e.message, "error"));
  document.getElementById("queueSearch").oninput = (e) => { state.queueSearch = e.target.value; ui.renderQueue(); };

  document.getElementById("sampleFilters").querySelectorAll(".chip").forEach((btn) => {
    btn.onclick = () => {
      state.sampleFilter = btn.dataset.sfilter;
      document.getElementById("sampleFilters").querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
      ui.renderSamples();
    };
  });
  document.getElementById("queueFilters").querySelectorAll(".chip").forEach((btn) => {
    btn.onclick = () => {
      state.queueFilter = btn.dataset.qfilter;
      document.getElementById("queueFilters").querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
      ui.renderQueue();
    };
  });
  document.getElementById("quickClean").onclick = () => runQuick("clean");
  document.getElementById("quickInjection").onclick = () => runQuick("injection");
  document.getElementById("quickReject").onclick = () => runQuick("reject");

  // Empty-state CTAs
  const emptyClean = document.getElementById("emptyQuickClean");
  if (emptyClean) emptyClean.onclick = () => runQuick("clean");
  const emptyInjection = document.getElementById("emptyQuickInjection");
  if (emptyInjection) emptyInjection.onclick = () => runQuick("injection");

  // Deep links from the Demo Hub / guide (?scenario=clean|injection|reject)
  handleDeepLink();
}

init().catch((err) => {
  ui.toast("Failed to initialize app: " + err.message, "error");
  console.error(err);
});
