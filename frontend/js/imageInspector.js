import { escapeHtml } from "./api.js";

/**
 * Módulo de Gestión Fotográfica + Editor Interactivo de Bounding Boxes:
 * - Diferenciación estricta entre Evidencia Original (SHA-256), Catálogo de Referencia e Ilustración IA.
 * - Zoom (100% - 350%) y desplazamiento (pan).
 * - Modo Dibujo Manual de Bounding Boxes sobre la imagen original para corregir detecciones IA.
 */
export class ImageInspector {
  constructor() {
    this.currentTab = "ORIGINAL"; // ORIGINAL | COMPARE | ILLUSTRATIVE
    this.selectedMediaIndex = 0;
    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;
    this.isDragging = false;
    this.dragStart = { x: 0, y: 0 };
    this.showBboxes = true;

    // Estado de dibujo manual de cajas
    this.drawMode = false;
    this.isDrawingRect = false;
    this.drawRectStart = null;
    this.tempRect = null;
    this.workingDetections = [];
    this.onDetectionsEdited = null;

    this.caseData = null;
    this._bindDomEvents();
  }

  _bindDomEvents() {
    document.querySelectorAll(".media-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        this.currentTab = tab.dataset.mediatab;
        this.selectedMediaIndex = 0;
        if (this.currentTab !== "ORIGINAL") this.setDrawMode(false);
        this.resetZoom();
        this.render();
      });
    });

    const chk = document.getElementById("chkShowBboxes");
    if (chk) {
      chk.addEventListener("change", () => {
        this.showBboxes = chk.checked;
        this.renderBboxes();
      });
    }

    document.getElementById("btnToggleDrawBbox")?.addEventListener("click", () => {
      if (this.currentTab !== "ORIGINAL") {
        this.currentTab = "ORIGINAL";
        this.render();
      }
      this.setDrawMode(!this.drawMode);
    });

    document.getElementById("btnZoomIn")?.addEventListener("click", () => this.setZoom(this.zoom + 0.35));
    document.getElementById("btnZoomOut")?.addEventListener("click", () => this.setZoom(this.zoom - 0.35));
    document.getElementById("btnZoomReset")?.addEventListener("click", () => this.resetZoom());

    const baRange = document.getElementById("baRangeInput");
    baRange?.addEventListener("input", (e) => {
      const pct = Number(e.target.value);
      const clip = document.getElementById("baBeforeClip");
      const div = document.getElementById("baDividerLine");
      if (clip) clip.style.clipPath = `inset(0 ${100 - pct}% 0 0)`;
      if (div) div.style.left = `${pct}%`;
    });

    const stage = document.getElementById("singleImageStage");
    const imgEl = document.getElementById("inspectorMainImg");

    if (stage && imgEl) {
      stage.addEventListener("wheel", (e) => {
        e.preventDefault();
        const delta = e.deltaY < 0 ? 0.2 : -0.2;
        this.setZoom(this.zoom + delta);
      });

      stage.addEventListener("mousedown", (e) => {
        if (this.drawMode && this.currentTab === "ORIGINAL") {
          const pt = this._clientToNormalizedCoords(e.clientX, e.clientY);
          if (!pt) return;
          this.isDrawingRect = true;
          this.drawRectStart = pt;
          this.tempRect = [pt.y, pt.x, pt.y, pt.x];
          e.preventDefault();
          return;
        }
        if (this.zoom <= 1.0) return;
        this.isDragging = true;
        this.dragStart = { x: e.clientX - this.panX, y: e.clientY - this.panY };
      });

      window.addEventListener("mousemove", (e) => {
        if (this.isDrawingRect && this.drawRectStart) {
          const pt = this._clientToNormalizedCoords(e.clientX, e.clientY);
          if (!pt) return;
          const ymin = Math.min(this.drawRectStart.y, pt.y);
          const ymax = Math.max(this.drawRectStart.y, pt.y);
          const xmin = Math.min(this.drawRectStart.x, pt.x);
          const xmax = Math.max(this.drawRectStart.x, pt.x);
          this.tempRect = [ymin, xmin, ymax, xmax];
          this.renderBboxes();
          return;
        }
        if (!this.isDragging) return;
        this.panX = e.clientX - this.dragStart.x;
        this.panY = e.clientY - this.dragStart.y;
        this._applyTransform();
      });

      window.addEventListener("mouseup", () => {
        if (this.isDrawingRect && this.tempRect) {
          const [ymin, xmin, ymax, xmax] = this.tempRect;
          this.isDrawingRect = false;
          this.tempRect = null;
          if (ymax - ymin >= 25 && xmax - xmin >= 25) {
            const labelInput = document.getElementById("newBboxLabelInput");
            const visSelect = document.getElementById("newBboxVisSelect");
            const defaultAsset = this.caseData?.expected_assets?.[0]?.raw_asset_name || "ACTIVO MARCADO MANUALMENTE";
            const lbl = (labelInput?.value || "").trim() || defaultAsset;
            const vis = visSelect?.value || "VISIBLE";

            this.workingDetections.push({
              label: lbl,
              matched_expected_asset: lbl,
              visibility: vis,
              observed_count: 1,
              confidence: 1.0,
              bbox: [Math.round(ymin), Math.round(xmin), Math.round(ymax), Math.round(xmax)],
              note: "Caja trazada manualmente por revisor",
            });
            if (this.onDetectionsEdited) this.onDetectionsEdited(this.workingDetections);
          }
          this.renderBboxes();
        }
        this.isDragging = false;
      });
    }
  }

  _clientToNormalizedCoords(clientX, clientY) {
    const img = document.getElementById("inspectorMainImg");
    if (!img) return null;
    const rect = img.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const x = Math.max(0, Math.min(1000, ((clientX - rect.left) / rect.width) * 1000));
    const y = Math.max(0, Math.min(1000, ((clientY - rect.top) / rect.height) * 1000));
    return { x, y };
  }

  setDrawMode(enabled) {
    this.drawMode = Boolean(enabled);
    const bar = document.getElementById("drawModeHelperBar");
    const stage = document.getElementById("singleImageStage");
    const btn = document.getElementById("btnToggleDrawBbox");
    bar?.classList.toggle("hidden", !this.drawMode);
    stage?.classList.toggle("drawing-mode", this.drawMode);
    if (btn) {
      btn.textContent = this.drawMode ? "✕ Salir Dibujo" : "✏️ Dibujar Caja";
    }
    if (this.drawMode) {
      this.showBboxes = true;
      const chk = document.getElementById("chkShowBboxes");
      if (chk) chk.checked = true;
      const labelInput = document.getElementById("newBboxLabelInput");
      if (labelInput && !labelInput.value && this.caseData?.expected_assets?.length) {
        labelInput.value = this.caseData.expected_assets[0].raw_asset_name;
      }
      this.renderBboxes();
    }
  }

  loadCase(detailPayload, preserveTab = false) {
    this.caseData = detailPayload;
    this.workingDetections = JSON.parse(JSON.stringify(detailPayload?.latest_run?.detections || []));
    if (!preserveTab) {
      this.currentTab = "ORIGINAL";
      this.selectedMediaIndex = 0;
    }
    this.setDrawMode(false);
    this.resetZoom();
    this.render();
  }

  removeDetectionAt(index) {
    this.workingDetections.splice(index, 1);
    this.renderBboxes();
    if (this.onDetectionsEdited) this.onDetectionsEdited(this.workingDetections);
  }

  setZoom(val) {
    this.zoom = Math.max(1.0, Math.min(3.5, Number(val.toFixed(2))));
    if (this.zoom === 1.0) {
      this.panX = 0;
      this.panY = 0;
    }
    this._applyTransform();
  }

  resetZoom() {
    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;
    this._applyTransform();
  }

  _applyTransform() {
    const inner = document.getElementById("zoomPanInner");
    const lbl = document.getElementById("zoomPctLabel");
    if (inner) {
      inner.style.transform = `translate(${this.panX}px, ${this.panY}px) scale(${this.zoom})`;
    }
    if (lbl) {
      lbl.textContent = `${Math.round(this.zoom * 100)}%`;
    }
  }

  render() {
    if (!this.caseData) return;
    const { originals = [], references = [], illustrative_ai = [] } = this.caseData.media || {};

    document.getElementById("countOrigMedia").textContent = originals.length;
    document.getElementById("countRefMedia").textContent = references.length;
    document.getElementById("countIllMedia").textContent = illustrative_ai.length;

    document.querySelectorAll(".media-tab").forEach((t) => {
      t.classList.toggle("active", t.dataset.mediatab === this.currentTab);
    });

    const banner = document.getElementById("mediaProvenanceBanner");
    const singleStage = document.getElementById("singleImageStage");
    const compareStage = document.getElementById("compareSideBySide");
    const sliderStage = document.getElementById("beforeAfterSliderStage");
    const mainImg = document.getElementById("inspectorMainImg");
    const thumbStrip = document.getElementById("mediaThumbStrip");

    if (this.currentTab === "SLIDER") {
      singleStage.classList.add("hidden");
      compareStage.classList.add("hidden");
      sliderStage?.classList.remove("hidden");
      banner.className = "provenance-banner illustrative";
      banner.innerHTML = `
        <span>🔀 COMPARADOR DESLIZANTE: Arrastra la barra central para contrastar Evidencia Recibida vs. Escena Corregida con IA</span>
        <span class="mono-small">⚠ SIMULACIÓN IA (NO EVIDENCIA)</span>
      `;
      const beforeImg = document.getElementById("baBeforeImg");
      const afterImg = document.getElementById("baAfterImg");
      const range = document.getElementById("baRangeInput");
      const clip = document.getElementById("baBeforeClip");
      const div = document.getElementById("baDividerLine");

      if (beforeImg) beforeImg.src = originals[0]?.public_url || "";
      if (afterImg) afterImg.src = illustrative_ai[0]?.public_url || references[0]?.public_url || originals[0]?.public_url || "";
      if (range) range.value = "50";
      if (clip) clip.style.clipPath = "inset(0 50% 0 0)";
      if (div) div.style.left = "50%";
      thumbStrip.innerHTML = "";
      return;
    }

    sliderStage?.classList.add("hidden");

    if (this.currentTab === "COMPARE") {
      singleStage.classList.add("hidden");
      compareStage.classList.remove("hidden");
      banner.className = "provenance-banner compare";
      banner.innerHTML = `
        <span>MODO COMPARACIÓN: Evidencia Original vs. Catálogo Fuente C / Referencia Visual IA</span>
        <span>Original inalterado</span>
      `;

      const origImg = document.getElementById("compareOrigImg");
      const refBox = document.getElementById("compareRefContent");
      origImg.src = originals[0]?.public_url || "";

      if (references.length > 0) {
        refBox.innerHTML = `<img src="${escapeHtml(references[0].public_url)}" alt="Referencia catálogo" />`;
      } else if (illustrative_ai.length > 0) {
        refBox.innerHTML = `<img src="${escapeHtml(illustrative_ai[0].public_url)}" alt="Referencia ilustrativa IA" />`;
      } else {
        refBox.innerHTML = `
          <div>
            <strong>Sin fotografía de referencia en Fuente C</strong>
            <p class="info-meta" style="margin-top:6px;">
              Usa la pestaña derecha <strong>"3. 🎨 Hacer Imagen IA"</strong> para generar la visualización esperada.
            </p>
          </div>
        `;
      }
      thumbStrip.innerHTML = "";
      return;
    }

    singleStage.classList.remove("hidden");
    compareStage.classList.add("hidden");

    const activeList = this.currentTab === "ORIGINAL" ? originals : illustrative_ai;
    const currentMedia = activeList[this.selectedMediaIndex] || activeList[0] || null;

    if (this.currentTab === "ORIGINAL") {
      const intact = currentMedia?.integrity?.intact !== false;
      const hashShort = currentMedia?.sha256_hash ? currentMedia.sha256_hash.slice(0, 16) : "N/A";
      banner.className = "provenance-banner original";
      banner.innerHTML = `
        <span>FOTOGRAFÍA ORIGINAL DE ENTREGA (${escapeHtml(currentMedia?.role_label || "CAMPO")})</span>
        <span class="mono-small">${intact ? "✓ ORIGINAL INALTERADO" : "⚠ VERIFICAR"} · SHA-256: ${escapeHtml(hashShort)}…</span>
      `;
    } else {
      banner.className = "provenance-banner illustrative";
      banner.innerHTML = `
        <span>⚠ CONTENIDO GENERADO POR IA — EXCLUSIVAMENTE ILUSTRATIVO (NO ES EVIDENCIA DOCUMENTAL DE ENTREGA)</span>
        <span class="mono-small">${escapeHtml(currentMedia?.role_label || "GUÍA IA")}</span>
      `;
    }

    mainImg.src = currentMedia ? currentMedia.public_url : "";
    this.renderBboxes();

    thumbStrip.innerHTML = activeList
      .map(
        (m, idx) => `
        <img
          src="${escapeHtml(m.public_url)}"
          class="strip-thumb ${idx === this.selectedMediaIndex ? "active" : ""} ${m.is_ai_generated ? "ai-kind" : ""}"
          data-idx="${idx}"
          title="${escapeHtml(m.role_label)}"
          alt="Miniatura"
        />
      `
      )
      .join("");

    thumbStrip.querySelectorAll(".strip-thumb").forEach((th) => {
      th.addEventListener("click", () => {
        this.selectedMediaIndex = Number(th.dataset.idx);
        this.resetZoom();
        this.render();
      });
    });
  }

  renderBboxes() {
    const svg = document.getElementById("bboxOverlaySvg");
    if (!svg) return;
    if (!this.showBboxes || this.currentTab !== "ORIGINAL") {
      svg.innerHTML = "";
      return;
    }

    const boxesHtml = (this.workingDetections || [])
      .filter((d) => Array.isArray(d.bbox) && d.bbox.length === 4)
      .map((d) => {
        const [ymin, xmin, ymax, xmax] = d.bbox;
        const w = Math.max(20, xmax - xmin);
        const h = Math.max(20, ymax - ymin);
        let stroke = "#10b981";
        let fill = "rgba(16, 185, 129, 0.12)";
        if (d.visibility === "PARTIAL") {
          stroke = "#f59e0b";
          fill = "rgba(245, 158, 11, 0.14)";
        } else if (d.visibility === "UNVERIFIABLE" || !d.matched_expected_asset) {
          stroke = "#ef4444";
          fill = "rgba(239, 68, 68, 0.14)";
        }
        const confPct = Math.round((d.confidence ?? 1) * 100);
        const labelText = `${d.label} (${confPct}%)`;
        const labelY = Math.max(26, ymin - 8);

        return `
          <g>
            <rect x="${xmin}" y="${ymin}" width="${w}" height="${h}"
                  fill="${fill}" stroke="${stroke}" stroke-width="5" rx="6" />
            <rect x="${xmin}" y="${labelY - 24}" width="${Math.min(980 - xmin, labelText.length * 11 + 22)}" height="26"
                  fill="${stroke}" rx="4" />
            <text x="${xmin + 8}" y="${labelY - 6}" fill="#070a12" font-size="18" font-weight="700" font-family="Inter, sans-serif">
              ${escapeHtml(labelText)}
            </text>
          </g>
        `;
      });

    if (this.tempRect) {
      const [ymin, xmin, ymax, xmax] = this.tempRect;
      boxesHtml.push(`
        <rect x="${xmin}" y="${ymin}" width="${Math.max(4, xmax - xmin)}" height="${Math.max(4, ymax - ymin)}"
              fill="rgba(56, 189, 248, 0.2)" stroke="#38bdf8" stroke-width="5" stroke-dasharray="10,6" rx="4" />
      `);
    }

    svg.innerHTML = boxesHtml.join("");
  }
}
