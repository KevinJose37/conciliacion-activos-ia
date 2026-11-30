/**
 * Cliente API modular hacia el backend FastAPI.
 */
async function requestJson(url, options = {}) {
  const res = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errBody = await res.json();
      detail = errBody.detail || errBody.message || detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  getSummary(mode) {
    return requestJson(`/api/v1/dashboard/summary?mode=${encodeURIComponent(mode)}`);
  },

  listCases({ mode, status = "TODOS", punto = "TODOS", search = "", reviewOnly = false }) {
    const params = new URLSearchParams();
    if (mode) params.set("mode", mode);
    if (status && status !== "TODOS") params.set("status", status);
    if (punto && punto !== "TODOS") params.set("punto", punto);
    if (search) params.set("search", search);
    if (reviewOnly) params.set("review_only", "true");
    return requestJson(`/api/v1/cases?${params.toString()}`);
  },

  getCaseDetail(caseId) {
    return requestJson(`/api/v1/cases/${encodeURIComponent(caseId)}`);
  },

  listQueue(mode, queueStatus = "ALL") {
    const params = new URLSearchParams({ mode: mode || "DEMO", queue_status: queueStatus });
    return requestJson(`/api/v1/pipeline/queue?${params.toString()}`);
  },

  ingestPipeline(payload) {
    return requestJson("/api/v1/pipeline/ingest", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  syncSheetsLive() {
    return requestJson("/api/v1/pipeline/sync-sheets", { method: "POST" });
  },

  pauseWorker() {
    return requestJson("/api/v1/pipeline/worker/pause", { method: "POST" });
  },

  resumeWorker() {
    return requestJson("/api/v1/pipeline/worker/resume", { method: "POST" });
  },

  retryFailedTasks(mode) {
    const q = mode ? `?mode=${encodeURIComponent(mode)}` : "";
    return requestJson(`/api/v1/pipeline/worker/retry-failed${q}`, { method: "POST" });
  },

  retrySingleCase(caseId, reason = "Reintento solicitado por operador") {
    return requestJson(`/api/v1/cases/${encodeURIComponent(caseId)}/retry`, {
      method: "POST",
      body: JSON.stringify({ reason, author_name: "Operador Consola" }),
    });
  },

  submitFeedback(caseId, payload) {
    return requestJson(`/api/v1/cases/${encodeURIComponent(caseId)}/feedback`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  saveManualBboxes(caseId, payload) {
    return requestJson(`/api/v1/cases/${encodeURIComponent(caseId)}/corrections/bboxes`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  applyReconciliationCorrection(caseId, payload) {
    return requestJson(`/api/v1/cases/${encodeURIComponent(caseId)}/corrections/reconcile`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  requestNewEvidence(caseId, instructions, authorName = "Auditor Operativo") {
    return requestJson(`/api/v1/cases/${encodeURIComponent(caseId)}/request-evidence`, {
      method: "POST",
      body: JSON.stringify({ author_name: authorName, instructions }),
    });
  },

  async uploadEvidenceFile(caseId, file) {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("role_label", "NUEVA_TOMA_CAMPO_CARGADA");
    formData.append("auto_reanalyze", "true");
    const res = await fetch(`/api/v1/cases/${encodeURIComponent(caseId)}/upload-evidence`, {
      method: "POST",
      body: formData,
    });
    if (!res.ok) throw new Error("Error cargando fotografía");
    return res.json();
  },

  generateIllustrativeAi(caseId, payload = {}) {
    return requestJson(`/api/v1/cases/${encodeURIComponent(caseId)}/generate-illustrative`, {
      method: "POST",
      body: JSON.stringify({
        generation_goal: payload.generation_goal || "COMPARATIVA_DISCREPANCIA",
        custom_prompt: payload.custom_prompt || null,
        author_name: payload.author_name || "Operador Visual",
      }),
    });
  },

  getAiSettings() {
    return requestJson("/api/v1/settings/ai");
  },

  updateAiSettings(payload) {
    return requestJson("/api/v1/settings/ai", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
};

export function statusBadgeClass(status) {
  switch (status) {
    case "Verificado":
      return "st-verificado";
    case "Coincidencia parcial":
      return "st-parcial";
    case "No verificable":
      return "st-noverificable";
    case "Posible discrepancia":
      return "st-discrepancia";
    case "Pendiente de revisión":
      return "st-pendiente";
    case "Requiere nueva evidencia":
      return "st-nuevaevidencia";
    case "Revisado":
      return "st-revisado";
    default:
      return "st-pendiente";
  }
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function showToast(message, type = "ok") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}
