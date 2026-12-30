/* Main entry — wire modules and start the app */

import { state, setRole } from "./state.js";
import { api, esc } from "./api.js";
import * as ui from "./ui.js";
import * as studio from "./studio.js";

window.appState = state;

function wireGuideModal() {
  const guideBtn = document.getElementById("guideBtn");
  const guideModal = document.getElementById("guideModal");
  const guideCloseBtn = document.getElementById("guideCloseBtn");
  if (!guideBtn || !guideModal || !guideCloseBtn) return;
  const closeGuide = () => {
    guideModal.hidden = true;
    guideBtn.focus();
  };
  guideBtn.onclick = () => {
    guideModal.hidden = false;
    guideCloseBtn.focus();
  };
  guideCloseBtn.onclick = closeGuide;
  guideModal.onclick = (e) => {
    if (e.target === guideModal) closeGuide();
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !guideModal.hidden) closeGuide();
  });
}

async function init() {
  wireGuideModal();
  await ui.loadInitial();
  await studio.initStudio();

  // Top nav tabs (workspace / studio)
  const navLinks = document.querySelectorAll(".top-links a[data-tab]");
  const studioPanel = document.getElementById("studioPanel");
  navLinks.forEach((link) => {
    link.onclick = (e) => {
      const tab = link.dataset.tab;
      e.preventDefault();
      if (tab === "studio") {
        studioPanel.style.display = "block";
        window.scrollTo({ top: 0, behavior: "smooth" });
      } else {
        studioPanel.style.display = "none";
      }
      navLinks.forEach((l) => l.classList.toggle("active", l === link));
    };
  });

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
  document.getElementById("quickClean").onclick = () => {
    const s = state.samples.find((x) => x.expected_route === "AUTO_CLEARED");
    if (s) ui.submitSample(s.case_id);
  };
  document.getElementById("quickInjection").onclick = () => {
    const s = state.samples.find((x) => x.case_id.includes("injection"));
    if (s) ui.submitSample(s.case_id);
  };
  document.getElementById("quickReject").onclick = () => {
    const s = state.samples.find((x) => x.expected_route === "REJECTED_PENDING_CONFIRMATION");
    if (s) ui.submitSample(s.case_id);
  };
}

init().catch((err) => {
  ui.toast("Failed to initialize app: " + err.message, "error");
  console.error(err);
});
