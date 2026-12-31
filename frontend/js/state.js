/* Application state */

export const state = {
  role: "maker",
  samples: [],
  sampleFilter: "ALL",
  cases: [],
  queueFilter: "ALL",
  queueSearch: "",
  selectedId: null,
  selectedCase: null,
  etag: null,
  audit: [],
  activeTab: "overview",
  checkFilter: "ALL",
  lastQuestion: null,
  showRawAudit: false,
  auditVerify: null,
  evidence: null,
  kybSummary: null,

  // studio
  customSamples: [],
  studioFilter: "ALL",
  customSearch: "",
  customTypeFilter: "ALL",
  studioCreating: false,
  editingCaseId: null,
  createdCase: null,

  // v2 resilient state
  initError: null,
  detailError: null,
  notices: {}, // key -> described error (secondary panels)
};

export function setRole(role) {
  state.role = role;
  const maker = document.getElementById("roleMaker");
  const checker = document.getElementById("roleChecker");
  if (maker) {
    maker.classList.toggle("active", role === "maker");
    maker.setAttribute("aria-pressed", String(role === "maker"));
  }
  if (checker) {
    checker.classList.toggle("active", role === "checker");
    checker.setAttribute("aria-pressed", String(role === "checker"));
  }
}
