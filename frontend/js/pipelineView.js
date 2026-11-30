import { escapeHtml } from "./api.js";

let selectedStageIndex = 5;

export function renderPipelineStages(stages, onStageSelect) {
  const track = document.getElementById("pipelineTrack");
  const inspector = document.getElementById("pipelineStageInspector");
  if (!track || !stages?.length) return;

  track.innerHTML = stages
    .map((st) => {
      const isSel = st.index === selectedStageIndex;
      const errHtml = st.errors > 0 ? `<span class="stage-err-badge">⚠ ${st.errors} err</span>` : `<span>0 err</span>`;
      return `
        <div class="stage-node status-${escapeHtml(st.status)} ${isSel ? "selected" : ""}" data-stage-idx="${st.index}">
          <div class="stage-top">
            <span>Etapa ${st.index}</span>
            <span>${st.progress_pct}%</span>
          </div>
          <div class="stage-title">${escapeHtml(st.name)}</div>
          <div class="stage-bar">
            <div class="stage-bar-fill" style="width: ${Math.min(100, st.progress_pct)}%"></div>
          </div>
          <div class="stage-meta">
            <span>Vol: ${st.volume}</span>
            ${errHtml}
          </div>
        </div>
      `;
    })
    .join("");

  track.querySelectorAll(".stage-node").forEach((node) => {
    node.addEventListener("click", () => {
      selectedStageIndex = Number(node.dataset.stageIdx);
      renderPipelineStages(stages, onStageSelect);
      if (onStageSelect) onStageSelect(selectedStageIndex);
    });
  });

  const activeStage = stages.find((s) => s.index === selectedStageIndex) || stages[0];
  if (inspector && activeStage) {
    inspector.innerHTML = `
      <div>
        <strong>Etapa ${activeStage.index} · ${escapeHtml(activeStage.name)}:</strong>
        <span>${escapeHtml(activeStage.description)}</span>
      </div>
      <div class="mono-small">
        Estado: <strong>${escapeHtml(activeStage.status)}</strong> ·
        Volumen: <strong>${activeStage.volume}</strong> ·
        Progreso: <strong>${activeStage.progress_pct}%</strong> ·
        Errores/Alertas: <strong>${activeStage.errors}</strong>
      </div>
    `;
  }
}

export function renderQueueSection({ queueMetrics, queueItems, activeQueueFilter, onFilterQueue, onOpenCase, onRetryCase }) {
  const countersEl = document.getElementById("queueCountersGrid");
  const listEl = document.getElementById("queueListContainer");
  if (!countersEl || !listEl) return;

  const defs = [
    { key: "ALL", label: "Total Cola", count: queueItems.length },
    { key: "PENDING", label: "Pendientes", count: queueMetrics.pending },
    { key: "PROCESSING", label: "Procesando", count: queueMetrics.processing },
    { key: "PROCESSED", label: "Procesados", count: queueMetrics.processed },
    { key: "FAILED", label: "Fallidos", count: queueMetrics.failed },
    { key: "IN_REVIEW", label: "En Revisión", count: queueMetrics.in_review },
    { key: "RETRIED_HISTORY", label: "Reintentados", count: queueMetrics.total_retried_tasks },
  ];

  countersEl.innerHTML = defs
    .slice(1)
    .map(
      (d) => `
      <div class="q-stat ${activeQueueFilter === d.key ? "active" : ""}" data-qfilter="${d.key}">
        <strong>${d.count}</strong>
        <span>${escapeHtml(d.label)}</span>
      </div>
    `
    )
    .join("");

  countersEl.querySelectorAll(".q-stat").forEach((el) => {
    el.addEventListener("click", () => {
      const k = el.dataset.qfilter;
      onFilterQueue(activeQueueFilter === k ? "ALL" : k);
    });
  });

  if (!queueItems.length) {
    listEl.innerHTML = `<div class="info-meta" style="padding:10px;">No hay tareas en este filtro de la cola.</div>`;
    return;
  }

  listEl.innerHTML = queueItems
    .map((item) => {
      const retryTag = item.retry_count > 0 ? ` · Reintentos: ${item.retry_count}` : "";
      const errBlock = item.last_error ? `<div class="queue-err-msg">${escapeHtml(item.last_error)}</div>` : "";
      return `
        <div class="queue-item q-${escapeHtml(item.queue_status)}">
          <div class="queue-item-top">
            <strong class="mono-small">${escapeHtml(item.case_code)}</strong>
            <span class="mono-small">${escapeHtml(item.queue_status)}${retryTag}</span>
          </div>
          <div class="ben-sub">${escapeHtml(item.beneficiary_name)} (${escapeHtml(item.cedula)})</div>
          <div class="queue-item-top">
            <span class="info-meta">Etapa: ${escapeHtml(item.current_stage)} (${item.stage_progress_pct}%)</span>
            <div style="display:flex; gap:5px;">
              <button class="btn btn-ghost btn-xs js-open-qcase" data-caseid="${item.case_id}">Abrir</button>
              <button class="btn btn-warn btn-xs js-retry-qcase" data-caseid="${item.case_id}">↻ Reintentar</button>
            </div>
          </div>
          ${errBlock}
        </div>
      `;
    })
    .join("");

  listEl.querySelectorAll(".js-open-qcase").forEach((btn) => {
    btn.addEventListener("click", () => onOpenCase(btn.dataset.caseid));
  });
  listEl.querySelectorAll(".js-retry-qcase").forEach((btn) => {
    btn.addEventListener("click", () => onRetryCase(btn.dataset.caseid));
  });
}

export function renderAuditLogs(logs) {
  const el = document.getElementById("auditLogsContainer");
  if (!el) return;
  if (!logs?.length) {
    el.innerHTML = `<div class="info-meta">Sin eventos recientes.</div>`;
    return;
  }
  el.innerHTML = logs
    .slice(0, 22)
    .map((lg) => {
      const timePart = (lg.created_at || "").split("T")[1]?.replace("+00:00", "Z") || lg.created_at;
      const codePrefix = lg.case_code ? `[${escapeHtml(lg.case_code)}] ` : "";
      return `
        <div class="log-entry lvl-${escapeHtml(lg.level)}">
          <div class="log-time">${escapeHtml(timePart)} · ${escapeHtml(lg.stage)} · ${escapeHtml(lg.actor)}</div>
          <div>${codePrefix}${escapeHtml(lg.message)}</div>
        </div>
      `;
    })
    .join("");
}
