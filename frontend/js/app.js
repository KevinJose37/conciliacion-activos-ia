import { api, escapeHtml, showToast, statusBadgeClass } from "./api.js";
import { ImageInspector } from "./imageInspector.js";
import { renderAuditLogs, renderPipelineStages, renderQueueSection } from "./pipelineView.js";
import { ReviewStudioController } from "./reviewPanel.js";

const state = {
  uiMode: "DEMO", // DEMO | ANALYSIS | REVIEW | CORRECTION
  dataMode: "DEMO", // DEMO | ANALYSIS
  statusFilter: "TODOS",
  puntoFilter: "TODOS",
  searchQuery: "",
  queueFilter: "ALL",
  lastSummary: null,
};

const inspector = new ImageInspector();
const studio = new ReviewStudioController(inspector, () => refreshAll());

let refreshTimer = null;
function scheduleRefresh(delayMs = 280) {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => refreshAll(), delayMs);
}

async function refreshAll() {
  try {
    const effectiveMode = state.dataMode;
    const reviewOnly = state.uiMode === "REVIEW" || state.uiMode === "CORRECTION";

    const [summary, casesRes, queueRes] = await Promise.all([
      api.getSummary(effectiveMode),
      api.listCases({
        mode: effectiveMode,
        status: state.statusFilter,
        punto: state.puntoFilter,
        search: state.searchQuery,
        reviewOnly,
      }),
      api.listQueue(effectiveMode, state.queueFilter),
    ]);

    state.lastSummary = summary;
    renderTopbarAndKpis(summary);
    renderPipelineStages(summary.pipeline_stages);
    renderStatusPills(summary.status_breakdown);
    renderCasesTable(casesRes.items);
    renderDiscrepancyVisualGallery(casesRes.items);
    renderQueueSection({
      queueMetrics: summary.queue_metrics,
      queueItems: queueRes.items,
      activeQueueFilter: state.queueFilter,
      onFilterQueue: (qf) => {
        state.queueFilter = qf;
        refreshAll();
      },
      onOpenCase: (cid) => studio.open(cid),
      onRetryCase: async (cid) => {
        await api.retrySingleCase(cid);
        showToast("Tarea re-encolada para nueva corrida.", "ok");
        scheduleRefresh(400);
      },
    });
    renderAuditLogs(summary.recent_logs);

    const exportBtn = document.getElementById("btnExportCorrectionsCsv");
    if (exportBtn) {
      exportBtn.href = `/api/v1/cases/corrections/export-csv?mode=${encodeURIComponent(effectiveMode)}`;
    }
  } catch (err) {
    console.error("Refresh error:", err);
  }
}

function renderTopbarAndKpis(summary) {
  const k = summary.kpis;
  document.getElementById("kpiProcessed").textContent = k.total_records_processed;
  document.getElementById("kpiProcessedSub").textContent = `de ${k.total_cases_ingested} casos en modo ${state.dataMode}`;
  document.getElementById("kpiBeneficiaries").textContent = k.total_beneficiaries;
  document.getElementById("kpiAssets").textContent = k.total_registered_assets;
  document.getElementById("kpiCatalogSub").textContent = `${k.catalog_reference_items} ítems en catálogo Fuente C`;
  document.getElementById("kpiPhotos").textContent = k.photos_analyzed;
  document.getElementById("kpiPhotosSub").textContent = `${k.total_original_photos} evidencias originales SHA-256`;
  document.getElementById("kpiVerified").textContent = k.verified_cases;
  document.getElementById("kpiDiscrepancies").textContent = k.potential_discrepancies;
  document.getElementById("kpiPendingReview").textContent = k.pending_review_cases;
  document.getElementById("kpiNewEvidence").textContent = k.requires_new_evidence_cases;

  document.getElementById("reviewBadgeCount").textContent = k.pending_review_cases + k.requires_new_evidence_cases;

  const paused = summary.queue_metrics.worker_paused;
  const pill = document.getElementById("workerStatusPill");
  pill.className = `worker-pill ${paused ? "paused" : "running"}`;
  pill.textContent = paused ? "Worker en Pausa" : "Worker Activo";
  document.getElementById("btnPauseWorker").classList.toggle("hidden", paused);
  document.getElementById("btnResumeWorker").classList.toggle("hidden", !paused);

  const ai = summary.ai_service;
  const dot = document.getElementById("aiProviderDot");
  const lbl = document.getElementById("aiProviderLabel");
  dot.className = `provider-dot ${ai.ai_key_configured ? "live" : "mock"}`;
  lbl.textContent = ai.ai_key_configured ? `IA: Gemini Live (${ai.vision_model})` : "IA: Mock Identificado (Configurar API Key)";
}

function renderStatusPills(breakdown) {
  const bar = document.getElementById("statusPillsBar");
  if (!bar || !breakdown) return;
  const entries = [
    ["TODOS", "Todos"],
    ["Verificado", `Verificado (${breakdown["Verificado"] || 0})`],
    ["Coincidencia parcial", `Coincidencia parcial (${breakdown["Coincidencia parcial"] || 0})`],
    ["Posible discrepancia", `Posible discrepancia (${breakdown["Posible discrepancia"] || 0})`],
    ["No verificable", `No verificable (${breakdown["No verificable"] || 0})`],
    ["Pendiente de revisión", `Pendiente revisión (${breakdown["Pendiente de revisión"] || 0})`],
    ["Requiere nueva evidencia", `Nueva evidencia (${breakdown["Requiere nueva evidencia"] || 0})`],
    ["Revisado", `Revisado (${breakdown["Revisado"] || 0})`],
  ];

  bar.innerHTML = entries
    .map(
      ([val, text]) =>
        `<button class="filter-pill ${state.statusFilter === val ? "active" : ""}" data-st="${escapeHtml(val)}">${escapeHtml(text)}</button>`
    )
    .join("");

  bar.querySelectorAll(".filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.statusFilter = btn.dataset.st;
      document.getElementById("filterStatusSelect").value = state.statusFilter;
      refreshAll();
    });
  });
}

function renderDiscrepancyVisualGallery(items) {
  const sec = document.getElementById("discrepancyVisualGallerySection");
  const grid = document.getElementById("discrepancyGalleryGrid");
  if (!sec || !grid) return;

  sec.classList.toggle("hidden", state.uiMode !== "CORRECTION");
  if (state.uiMode !== "CORRECTION") return;

  const nonMatching = (items || []).filter(
    (c) => !["Verificado", "Revisado"].includes(c.classification_status)
  );

  if (!nonMatching.length) {
    grid.innerHTML = `<div style="padding:20px; color:var(--text-secondary);">No hay discrepancias pendientes en el modo <strong>${escapeHtml(state.dataMode)}</strong>. Cambia el selector "Fuente de discrepancias" arriba entre Casos Demo y Casos Reales (Google Sheets).</div>`;
    return;
  }

  grid.innerHTML = nonMatching
    .map((c) => {
      const origUrl = c.thumb_rel_path ? `/media/${escapeHtml(c.thumb_rel_path)}` : "";
      const illUrl = c.illustrative_rel_path ? `/media/${escapeHtml(c.illustrative_rel_path)}` : "";
      return `
        <article class="disc-card">
          <div class="disc-card-head">
            <div>
              <span class="mono-code">${escapeHtml(c.case_code)}</span>
              <strong style="margin-left:6px;">${escapeHtml(c.beneficiary_name)}</strong>
            </div>
            <span class="status-badge ${statusBadgeClass(c.classification_status)}">${escapeHtml(c.classification_status)}</span>
          </div>

          ${
            origUrl && illUrl
              ? `
              <div class="card-ba-box">
                <img src="${illUrl}" alt="Escena corregida IA" />
                <div class="ba-before-clip js-card-clip" style="clip-path: inset(0 50% 0 0);">
                  <img src="${origUrl}" alt="Evidencia original" />
                </div>
                <div class="ba-divider js-card-div" style="left: 50%;">
                  <div class="ba-handle">◄ ►</div>
                </div>
                <span class="ba-floating-tag left">ANTES: RECIBIDO</span>
                <span class="ba-floating-tag right">DESPUÉS: CORREGIDO CON IA</span>
                <input type="range" class="ba-range js-card-slider" min="0" max="100" value="50" title="Arrastra para comparar escena recibida vs. corregida con IA" />
              </div>
              `
              : `
              <div class="disc-visual-pair">
                <div class="disc-img-box">
                  <span class="disc-img-tag orig">EVIDENCIA RECIBIDA</span>
                  ${origUrl ? `<img src="${origUrl}" alt="Evidencia recibida" />` : `<div style="height:155px;"></div>`}
                </div>
                <div class="disc-img-box">
                  <span class="disc-img-tag ai">⚠ ESCENA CORREGIDA IA</span>
                  <div style="height:155px; display:grid; place-items:center; padding:10px; font-size:11px; color:#fde68a; text-align:center;">Pulsa "Hacer Imagen IA" abajo</div>
                </div>
              </div>
              `
          }

          <div class="disc-card-body">
            <div><span class="info-meta">Reportado en campo:</span> <strong>"${escapeHtml(c.reported_free_text || "—")}"</strong></div>
            <div><span class="info-meta">Exigido en Fuente B:</span> ${escapeHtml(c.expected_assets_summary || "—")}</div>
            <div class="disc-card-actions">
              <button class="btn btn-secondary btn-xs js-gal-correct" data-cid="${c.id}">🛠️ Corregir / Dibujar Caja</button>
              <button class="btn btn-magic btn-xs js-gal-imggen" data-cid="${c.id}">🔀 Ampliar Slider / Hacer Imagen IA</button>
            </div>
          </div>
        </article>
      `;
    })
    .join("");

  grid.querySelectorAll(".js-card-slider").forEach((rng) => {
    rng.addEventListener("input", (e) => {
      const pct = Number(e.target.value);
      const box = rng.closest(".card-ba-box");
      const clip = box?.querySelector(".js-card-clip");
      const div = box?.querySelector(".js-card-div");
      if (clip) clip.style.clipPath = `inset(0 ${100 - pct}% 0 0)`;
      if (div) div.style.left = `${pct}%`;
    });
  });

  grid.querySelectorAll(".js-gal-correct").forEach((btn) => {
    btn.addEventListener("click", () => studio.open(btn.dataset.cid, "CORRECT", "ORIGINAL"));
  });
  grid.querySelectorAll(".js-gal-imggen").forEach((btn) => {
    btn.addEventListener("click", () => studio.open(btn.dataset.cid, "IMGGEN", "SLIDER"));
  });
}

function renderCasesTable(items) {
  const wrap = document.getElementById("casesListContainer");
  if (!wrap) return;

  if (!items?.length) {
    const emptyHint =
      state.dataMode === "ANALYSIS"
        ? `No hay casos reales con estos filtros. Haz clic en <strong>"Ingerir y Conciliar Lote Real"</strong> arriba para leer registros y fotografías reales de Google Sheets.`
        : `No se encontraron casos con los filtros seleccionados.`;
    wrap.innerHTML = `<div style="padding:26px; text-align:center; color:var(--text-secondary);">${emptyHint}</div>`;
    return;
  }

  wrap.innerHTML = `
    <table class="cases-table">
      <thead>
        <tr>
          <th>Evidencia / Caso</th>
          <th>Beneficiario y Punto</th>
          <th>Activos Documentados vs. Reportado</th>
          <th>Estado Clasificación</th>
          <th>Confianza / Guía IA</th>
          <th>Acciones y Corrección</th>
        </tr>
      </thead>
      <tbody>
        ${items
          .map((c) => {
            const thumbUrl = c.thumb_rel_path ? `/media/${escapeHtml(c.thumb_rel_path)}` : "";
            const confPct = Math.round((c.latest_confidence || 0) * 100);
            const isMismatch = !["Verificado", "Revisado"].includes(c.classification_status);
            const aiTag =
              c.illustrative_count > 0
                ? `<div class="ben-sub" style="color:#fbbf24;">🖼 ${c.illustrative_count} Guía(s) IA lista(s)</div>`
                : "";
            const corTag =
              c.corrections_count > 0
                ? `<div class="ben-sub" style="color:#34d399;">✓ ${c.corrections_count} corrección(es)</div>`
                : "";

            return `
              <tr class="case-row" data-caseid="${c.id}">
                <td>
                  <div class="case-thumb-cell">
                    ${thumbUrl ? `<img src="${thumbUrl}" class="mini-thumb" alt="Evidencia" />` : `<div class="mini-thumb"></div>`}
                    <div>
                      <div class="mono-code">${escapeHtml(c.case_code)}</div>
                      <div class="ben-sub">Run #${c.current_run_version}</div>
                    </div>
                  </div>
                </td>
                <td>
                  <div class="ben-primary">${escapeHtml(c.beneficiary_name)}</div>
                  <div class="ben-sub">CC ${escapeHtml(c.cedula)} · ${escapeHtml(c.department_point)}</div>
                </td>
                <td>
                  <div class="assets-trunc">${escapeHtml(c.expected_assets_summary || "—")}</div>
                  <div class="ben-sub">Campo: "${escapeHtml(c.reported_free_text || "—")}"</div>
                </td>
                <td>
                  <span class="status-badge ${statusBadgeClass(c.classification_status)}">${escapeHtml(c.classification_status)}</span>
                </td>
                <td class="mono-small">
                  <div><strong>${confPct}%</strong></div>
                  ${aiTag}
                  ${corTag}
                </td>
                <td>
                  <div style="display:flex; gap:5px; flex-wrap:wrap;">
                    <button class="btn btn-secondary btn-xs js-open-diag" data-caseid="${c.id}">Inspeccionar</button>
                    ${
                      isMismatch
                        ? `
                        <button class="btn btn-outline-cyan btn-xs js-open-cor" data-caseid="${c.id}">🛠️ Corregir</button>
                        <button class="btn btn-magic btn-xs js-open-img" data-caseid="${c.id}">🎨 Imagen IA</button>
                      `
                        : ""
                    }
                  </div>
                </td>
              </tr>
            `;
          })
          .join("")}
      </tbody>
    </table>
  `;

  wrap.querySelectorAll(".case-row").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      studio.open(row.dataset.caseid, "DIAGNOSTIC", "ORIGINAL");
    });
  });

  wrap.querySelectorAll(".js-open-diag").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      studio.open(btn.dataset.caseid, "DIAGNOSTIC", "ORIGINAL");
    });
  });

  wrap.querySelectorAll(".js-open-cor").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      studio.open(btn.dataset.caseid, "CORRECT", "ORIGINAL");
    });
  });

  wrap.querySelectorAll(".js-open-img").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      studio.open(btn.dataset.caseid, "IMGGEN", "SLIDER");
    });
  });
}

function switchUiMode(newUiMode) {
  state.uiMode = newUiMode;
  if (newUiMode === "DEMO") {
    state.dataMode = "DEMO";
  } else if (newUiMode === "ANALYSIS") {
    state.dataMode = "ANALYSIS";
  }

  document.querySelectorAll(".mode-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === newUiMode);
  });

  const titleEl = document.getElementById("modeBannerTitle");
  const descEl = document.getElementById("modeBannerDesc");
  const analysisControls = document.getElementById("analysisIngestControls");
  const corDatasetSwitch = document.getElementById("correctionDatasetSwitch");
  const corSelect = document.getElementById("correctionSourceModeSelect");
  const primaryBtn = document.getElementById("btnPrimaryIngest");
  const casesTitle = document.getElementById("casesSectionTitle");

  if (corSelect) corSelect.value = state.dataMode;

  if (newUiMode === "DEMO") {
    titleEl.textContent = "Modo Demostración End-to-End (Datos Sintéticos)";
    descEl.textContent =
      "Prueba integral de los 7 estados, corrección de discrepancias, dibujo de cajas y láminas comparativas IA.";
    analysisControls.classList.add("hidden");
    corDatasetSwitch?.classList.add("hidden");
    primaryBtn.textContent = "Reiniciar y Ejecutar Demo";
    casesTitle.textContent = "Explorador de Casos Sintéticos";
  } else if (newUiMode === "ANALYSIS") {
    titleEl.textContent = "Modo Análisis Real (Google Sheets: P.22_UNI + ACTIVOS + FOTO)";
    descEl.textContent =
      "Cruza beneficiarios y activos reales por cédula, descarga fotografías originales verificadas con SHA-256 y genera guías IA en discrepancias.";
    analysisControls.classList.remove("hidden");
    corDatasetSwitch?.classList.add("hidden");
    primaryBtn.textContent = "Ingerir Lote Google Sheets";
    casesTitle.textContent = "Conciliación sobre Fuentes Reales de Google Sheets";
  } else if (newUiMode === "CORRECTION") {
    titleEl.textContent = `Estudio de Corrección e Imágenes IA (${state.dataMode === "ANALYSIS" ? "Google Sheets Real" : "Demo"})`;
    descEl.textContent =
      "Visualiza lado a lado qué se observó vs. cómo debe verse la entrega correcta (IA Ilustrativa), corrige activos/cajas o genera nuevas vistas.";
    analysisControls.classList.toggle("hidden", state.dataMode !== "ANALYSIS");
    corDatasetSwitch?.classList.remove("hidden");
    primaryBtn.textContent = state.dataMode === "ANALYSIS" ? "Ingerir Más Casos Reales" : "Reiniciar Casos Demo";
    casesTitle.textContent = "Listado de Discrepancias para Corrección";
  } else {
    titleEl.textContent = `Modo Revisión Humana Activo (Datos: ${state.dataMode})`;
    descEl.textContent =
      "Estación enfocada en discrepancias, coincidencias parciales y evidencias insuficientes para documentar decisiones y cerrar casos.";
    analysisControls.classList.toggle("hidden", state.dataMode !== "ANALYSIS");
    corDatasetSwitch?.classList.remove("hidden");
    primaryBtn.textContent = state.dataMode === "ANALYSIS" ? "Ingerir Más Casos Reales" : "Reiniciar Casos Demo";
    casesTitle.textContent = "Cola Prioritaria de Revisión Humana";
  }

  refreshAll();
}

async function openSettingsModal() {
  document.getElementById("settingsModalBackdrop")?.classList.remove("hidden");
  await renderSettingsModalContent();
}

async function renderSettingsModalContent() {
  const summary = state.lastSummary || (await api.getSummary(state.dataMode));
  const ai = summary.ai_service;

  document.getElementById("currentAiStatusBox").innerHTML = `
    <div><strong>Proveedor Activo:</strong> ${escapeHtml(ai.active_provider)}</div>
    <div><strong>Estado de Clave:</strong> <code>${escapeHtml(ai.key_status_label)}</code> · Archivo: <code>${escapeHtml(ai.env_file_path)}</code></div>
  `;
  document.getElementById("inputVisionModel").value = ai.vision_model || "gemini-2.5-flash";
  document.getElementById("inputImageModel").value = ai.image_model || "imagen-3.0-generate-002";

  const srcContainer = document.getElementById("sourcesHealthList");
  srcContainer.innerHTML = (summary.source_connections || [])
    .map(
      (s) => `
      <div class="source-row ${s.http_status >= 400 ? "err" : ""}">
        <div class="flex-between">
          <strong>${escapeHtml(s.source_label)}</strong>
          <span class="mono-small">HTTP ${s.http_status} · ${escapeHtml(s.status_badge)} · ${s.total_rows.toLocaleString()} filas</span>
        </div>
        <div class="info-meta" style="margin-top:3px;">${escapeHtml(s.diagnostic_message)}</div>
      </div>
    `
    )
    .join("");
}

function connectSseStream() {
  const es = new EventSource("/api/v1/pipeline/events");
  const badge = document.getElementById("liveStreamBadge");

  es.onmessage = (evt) => {
    try {
      const payload = JSON.parse(evt.data);
      if (payload.event && payload.event !== "connected") {
        scheduleRefresh(220);
      }
    } catch (_) {}
  };

  es.onerror = () => {
    if (badge) badge.innerHTML = `<span class="pulse-dot"></span> Reconectando stream...`;
  };
  es.onopen = () => {
    if (badge) badge.innerHTML = `<span class="pulse-dot"></span> Tiempo real activo`;
  };
}

function initEventListeners() {
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchUiMode(btn.dataset.mode));
  });

  document.getElementById("correctionSourceModeSelect")?.addEventListener("change", (e) => {
    state.dataMode = e.target.value;
    switchUiMode(state.uiMode);
  });

  document.getElementById("btnPrimaryIngest")?.addEventListener("click", async () => {
    if (state.dataMode === "DEMO") {
      showToast("Reiniciando dataset sintético y ejecutando pipeline...", "ok");
      await api.ingestPipeline({ mode: "DEMO", limit: 10, reset_mode_data: true, auto_start_worker: true });
      refreshAll();
    } else {
      document.getElementById("btnIngestRealBatch")?.click();
    }
  });

  document.getElementById("btnIngestRealBatch")?.addEventListener("click", async () => {
    const punto = document.getElementById("ingestPuntoSelect").value;
    const limit = Number(document.getElementById("ingestBatchSize").value || 15);
    try {
      showToast(`Ingiriendo ${limit} casos reales de Google Sheets y verificando fotografías...`, "ok");
      const res = await api.ingestPipeline({
        mode: "ANALYSIS",
        limit,
        punto_filter: punto,
        reset_mode_data: false,
        auto_start_worker: true,
      });
      showToast(
        `Ingeridos ${res.ingested_cases} casos reales (${res.downloaded_original_photos} fotos SHA-256). Analizando en cola...`,
        "ok"
      );
      refreshAll();
    } catch (err) {
      showToast(`Error en ingesta real: ${err.message}`, "warn");
    }
  });

  document.getElementById("btnSyncLiveSheets")?.addEventListener("click", async () => {
    try {
      showToast("Sincronizando hojas mediante Google Sheets CLI...", "ok");
      await api.syncSheetsLive();
      showToast("Fuentes verificadas y actualizadas.", "ok");
      refreshAll();
    } catch (err) {
      showToast(`Error sincronizando GSheets: ${err.message}`, "warn");
    }
  });

  document.getElementById("btnPauseWorker")?.addEventListener("click", async () => {
    await api.pauseWorker();
    showToast("Cola de procesamiento en pausa.", "warn");
    refreshAll();
  });
  document.getElementById("btnResumeWorker")?.addEventListener("click", async () => {
    await api.resumeWorker();
    showToast("Cola de procesamiento reanudada.", "ok");
    refreshAll();
  });
  document.getElementById("btnRetryFailed")?.addEventListener("click", async () => {
    const res = await api.retryFailedTasks(state.dataMode);
    showToast(`Se re-encolaron ${res.retried_count} tarea(s) fallida(s).`, "ok");
    refreshAll();
  });

  document.getElementById("searchCasesInput")?.addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    scheduleRefresh(200);
  });
  document.getElementById("filterStatusSelect")?.addEventListener("change", (e) => {
    state.statusFilter = e.target.value;
    refreshAll();
  });
  document.getElementById("filterPuntoSelect")?.addEventListener("change", (e) => {
    state.puntoFilter = e.target.value;
    refreshAll();
  });

  document.getElementById("btnOpenSettings")?.addEventListener("click", openSettingsModal);
  document.getElementById("btnCloseSettings")?.addEventListener("click", () => {
    document.getElementById("settingsModalBackdrop")?.classList.add("hidden");
  });
  document.getElementById("btnRefreshSourcesModal")?.addEventListener("click", async () => {
    await api.syncSheetsLive();
    await refreshAll();
    await renderSettingsModalContent();
    showToast("Diagnóstico de fuentes actualizado.", "ok");
  });

  document.getElementById("aiConfigForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const keyVal = document.getElementById("inputGeminiApiKey").value.trim();
    const vModel = document.getElementById("inputVisionModel").value.trim();
    const iModel = document.getElementById("inputImageModel").value.trim();
    await api.updateAiSettings({
      gemini_api_key: keyVal || null,
      vision_model: vModel,
      image_model: iModel,
      clear_key: false,
    });
    document.getElementById("inputGeminiApiKey").value = "";
    await refreshAll();
    await renderSettingsModalContent();
    showToast("Configuración guardada de forma segura en .env del servidor.", "ok");
  });

  document.getElementById("btnClearAiKey")?.addEventListener("click", async () => {
    await api.updateAiSettings({ clear_key: true });
    document.getElementById("inputGeminiApiKey").value = "";
    await refreshAll();
    await renderSettingsModalContent();
    showToast("Activo Motor Mock Determinista claramente identificado.", "warn");
  });
}

initEventListeners();
connectSseStream();
refreshAll();
