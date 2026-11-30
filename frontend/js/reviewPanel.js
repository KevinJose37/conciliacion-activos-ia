import { api, escapeHtml, showToast, statusBadgeClass } from "./api.js";

export class ReviewStudioController {
  constructor(imageInspector, onCaseMutated) {
    this.inspector = imageInspector;
    this.onCaseMutated = onCaseMutated;
    this.currentCaseId = null;
    this.currentDetail = null;
    this.activeRightTab = "DIAGNOSTIC"; // DIAGNOSTIC | CORRECT | IMGGEN

    this.inspector.onDetectionsEdited = () => this._renderEditableBboxesList();
    this._bindEvents();
  }

  _bindEvents() {
    document.getElementById("btnCloseStudio")?.addEventListener("click", () => this.close());
    document.getElementById("caseModalBackdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "caseModalBackdrop") this.close();
    });

    // Sub-pestañas derechas del Estudio
    document.querySelectorAll(".r-tab").forEach((btn) => {
      btn.addEventListener("click", () => this.switchRightTab(btn.dataset.rtab));
    });

    document.getElementById("btnQuickOpenImgGen")?.addEventListener("click", () => {
      this.switchRightTab("IMGGEN");
      if ((this.currentDetail?.media?.illustrative_ai || []).length > 0) {
        this.inspector.currentTab = "SLIDER";
        this.inspector.render();
      }
    });

    document.getElementById("btnQuickOpenCorrector")?.addEventListener("click", () => {
      this.switchRightTab("CORRECT");
    });

    document.getElementById("btnActivateBboxEditorFromTab")?.addEventListener("click", () => {
      this.inspector.currentTab = "ORIGINAL";
      this.inspector.render();
      this.inspector.setDrawMode(true);
    });

    // Guardar cajas delimitadoras dibujadas / corregidas manualmente
    document.getElementById("btnSaveManualBboxes")?.addEventListener("click", async () => {
      if (!this.currentCaseId) return;
      try {
        await api.saveManualBboxes(this.currentCaseId, {
          author_name: document.getElementById("fbAuthorInput").value.trim() || "Auditor Visual",
          detections: this.inspector.workingDetections,
          resolution_notes: "Cajas delimitadoras ajustadas manualmente sobre la fotografía original",
          new_status: null,
        });
        showToast("Cajas delimitadoras guardadas en nueva corrida auditada.", "ok");
        this.inspector.setDrawMode(false);
        await this.refreshCurrent(true);
        if (this.onCaseMutated) this.onCaseMutated();
      } catch (err) {
        showToast(`Error guardando cajas: ${err.message}`, "warn");
      }
    });

    // Plantillas rápidas de comentarios en pestaña Diagnóstico
    document.querySelectorAll("#quickFeedbackChips .chip-btn").forEach((chip) => {
      chip.addEventListener("click", () => {
        const cat = chip.dataset.cat;
        const txt = chip.dataset.text;
        document.getElementById("fbCategorySelect").value = cat;
        const area = document.getElementById("fbCommentInput");
        area.value = area.value ? `${area.value} ${txt}` : txt;
        area.focus();
      });
    });

    // Formulario Feedback / Reintento contextualizado
    document.getElementById("feedbackForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!this.currentCaseId) return;
      const triggerRetry = e.submitter?.dataset?.reanalyze === "true";

      const payload = {
        author_name: document.getElementById("fbAuthorInput").value.trim() || "Auditor Operativo",
        feedback_category: document.getElementById("fbCategorySelect").value,
        comment_text: document.getElementById("fbCommentInput").value.trim(),
        decision_status_override: document.getElementById("fbDecisionSelect").value || null,
        request_new_evidence: document.getElementById("fbDecisionSelect").value === "Requiere nueva evidencia",
        trigger_retry_analysis: triggerRetry,
      };

      try {
        await api.submitFeedback(this.currentCaseId, payload);
        document.getElementById("fbCommentInput").value = "";
        showToast(
          triggerRetry
            ? "Feedback guardado y nueva corrida encolada incorporando comentarios previos."
            : "Evaluación y comentario registrados en el historial.",
          "ok"
        );
        await this.refreshCurrent(true);
        if (this.onCaseMutated) this.onCaseMutated();
      } catch (err) {
        showToast(`Error guardando feedback: ${err.message}`, "warn");
      }
    });

    // Botones rápidos de Corrección (Pestaña 2: Corregir Discrepancia)
    document.getElementById("btnQuickHomologate")?.addEventListener("click", () => {
      const c = this.currentDetail?.case;
      const assetsStr = (this.currentDetail?.expected_assets || []).map((a) => a.raw_asset_name).join(", ");
      document.getElementById("corActionSelect").value = "HOMOLOGAR_SINONIMO";
      document.getElementById("corTargetStatusSelect").value = "Revisado";
      document.getElementById("chkCorAutoGenVisual").checked = false;
      document.getElementById("corNotesTextarea").value =
        `Se homologa término reportado en campo ("${c?.reported_free_text || ""}") con la denominación oficial de Fuente B (${assetsStr}). Evidencia visual consistente.`;
    });

    document.getElementById("btnQuickWrongBeneficiary")?.addEventListener("click", () => {
      const c = this.currentDetail?.case;
      document.getElementById("corActionSelect").value = "CORREGIR_ASOCIACION_CEDULA";
      document.getElementById("corTargetStatusSelect").value = "Requiere nueva evidencia";
      document.getElementById("chkCorAutoGenVisual").checked = true;
      document.getElementById("corNotesTextarea").value =
        `La fotografía recibida ("${c?.reported_free_text || ""}") no corresponde a los activos asignados a la cédula ${c?.cedula}. Se emite orden de subsanación con lámina visual guía IA de los activos correctos.`;
    });

    document.getElementById("btnQuickUnboxOrder")?.addEventListener("click", () => {
      document.getElementById("corActionSelect").value = "ORDEN_SUBSANACION_CAMPO";
      document.getElementById("corTargetStatusSelect").value = "Requiere nueva evidencia";
      document.getElementById("chkCorAutoGenVisual").checked = true;
      document.getElementById("corNotesTextarea").value =
        `Activos parcialmente cubiertos por embalaje o con ángulo/contraluz deficiente. Se solicita nueva toma desembalada siguiendo la guía ilustrativa IA adjunta.`;
    });

    // Submit de Corrección Trazable
    document.getElementById("reconcileCorrectionForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!this.currentCaseId) return;

      const adjustedAssets = [];
      document.querySelectorAll(".edit-asset-row").forEach((row) => {
        adjustedAssets.push({
          expected_asset_id: row.dataset.assetid,
          raw_asset_name: row.querySelector(".js-edit-aname").value.trim(),
          expected_quantity: Math.max(1, Number(row.querySelector(".js-edit-aqty").value || 1)),
          sheet_prior_observation: row.querySelector(".js-edit-aobs").value.trim(),
        });
      });

      const autoGen = document.getElementById("chkCorAutoGenVisual").checked;
      try {
        await api.applyReconciliationCorrection(this.currentCaseId, {
          author_name: document.getElementById("fbAuthorInput").value.trim() || "Auditor de Conciliación",
          correction_action: document.getElementById("corActionSelect").value,
          updated_reported_text: document.getElementById("corReportedTextInput").value.trim(),
          adjusted_assets: adjustedAssets,
          resolution_notes: document.getElementById("corNotesTextarea").value.trim(),
          target_status: document.getElementById("corTargetStatusSelect").value,
          auto_generate_visual_guide: autoGen,
        });
        document.getElementById("corNotesTextarea").value = "";
        showToast(
          autoGen
            ? "Corrección aplicada y lámina comparativa IA generada para subsanación."
            : "Corrección aplicada y registrada con auditoría Antes → Después.",
          "ok"
        );
        await this.refreshCurrent(true);
        if (autoGen) {
          this.inspector.currentTab = "ILLUSTRATIVE";
          this.inspector.selectedMediaIndex = 0;
          this.inspector.render();
        }
        if (this.onCaseMutated) this.onCaseMutated();
      } catch (err) {
        showToast(`Error aplicando corrección: ${err.message}`, "warn");
      }
    });

    // Selector de objetivo en Generador de Imágenes IA cambia el prompt sugerido
    document.getElementById("imgGenGoalSelect")?.addEventListener("change", (e) => {
      const goal = e.target.value;
      const prompts = this.currentDetail?.suggested_prompts || {};
      if (prompts[goal]) {
        document.getElementById("imgGenPromptTextarea").value = prompts[goal];
      }
    });

    // Submit Generador de Imágenes IA (Pestaña 3)
    document.getElementById("imgGenForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!this.currentCaseId) return;
      const goal = document.getElementById("imgGenGoalSelect").value;
      const customPrompt = document.getElementById("imgGenPromptTextarea").value.trim();

      try {
        showToast("Generando visualización ilustrativa IA sellada...", "ok");
        await api.generateIllustrativeAi(this.currentCaseId, {
          generation_goal: goal,
          custom_prompt: customPrompt,
          author_name: document.getElementById("fbAuthorInput").value.trim() || "Operador Visual",
        });
        await this.refreshCurrent(true);
        this.inspector.currentTab = "ILLUSTRATIVE";
        this.inspector.selectedMediaIndex = 0;
        this.inspector.render();
        showToast("Imagen IA generada y mostrada en el visor izquierdo (no documental).", "ok");
        if (this.onCaseMutated) this.onCaseMutated();
      } catch (err) {
        showToast(`Error generando imagen IA: ${err.message}`, "warn");
      }
    });

    // Reintento directo con historial inmutable
    document.getElementById("btnRetrySingleCase")?.addEventListener("click", async () => {
      if (!this.currentCaseId) return;
      try {
        await api.retrySingleCase(
          this.currentCaseId,
          "Re-ejecución manual incorporando comentarios acumulados del revisor"
        );
        showToast("Nueva corrida encolada (las corridas anteriores se mantienen intactas).", "ok");
        setTimeout(() => this.refreshCurrent(true), 900);
        if (this.onCaseMutated) this.onCaseMutated();
      } catch (err) {
        showToast(`No se pudo reintentar: ${err.message}`, "warn");
      }
    });

    // Solicitar nueva evidencia
    document.getElementById("btnRequestEvidenceModal")?.addEventListener("click", async () => {
      if (!this.currentCaseId) return;
      const note =
        document.getElementById("fbCommentInput").value.trim() ||
        "Se solicita nueva fotografía frontal nítida, sin contraluz y mostrando el activo fuera de embalaje.";
      try {
        await api.requestNewEvidence(
          this.currentCaseId,
          note,
          document.getElementById("fbAuthorInput").value.trim() || "Auditor Operativo"
        );
        showToast("Caso marcado como 'Requiere nueva evidencia' y registrado en auditoría.", "ok");
        await this.refreshCurrent(true);
        if (this.onCaseMutated) this.onCaseMutated();
      } catch (err) {
        showToast(`Error: ${err.message}`, "warn");
      }
    });

    // Adjuntar nueva foto original
    document.getElementById("inputUploadEvidence")?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file || !this.currentCaseId) return;
      try {
        await api.uploadEvidenceFile(this.currentCaseId, file);
        showToast("Nueva evidencia original almacenada con hash SHA-256 y re-análisis iniciado.", "ok");
        e.target.value = "";
        setTimeout(() => this.refreshCurrent(true), 900);
        if (this.onCaseMutated) this.onCaseMutated();
      } catch (err) {
        showToast(`Error subiendo evidencia: ${err.message}`, "warn");
      }
    });
  }

  switchRightTab(tabKey) {
    this.activeRightTab = tabKey;
    document.querySelectorAll(".r-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.rtab === tabKey);
    });
    document.getElementById("rtabDiagnostic")?.classList.toggle("hidden", tabKey !== "DIAGNOSTIC");
    document.getElementById("rtabCorrect")?.classList.toggle("hidden", tabKey !== "CORRECT");
    document.getElementById("rtabImgGen")?.classList.toggle("hidden", tabKey !== "IMGGEN");
  }

  async open(caseId, initialRightTab = "DIAGNOSTIC", initialLeftMediaTab = "ORIGINAL") {
    this.currentCaseId = caseId;
    document.getElementById("caseModalBackdrop")?.classList.remove("hidden");
    this.switchRightTab(initialRightTab);
    await this.refreshCurrent(false);
    if (initialLeftMediaTab !== "ORIGINAL") {
      this.inspector.currentTab = initialLeftMediaTab;
      this.inspector.render();
    }
  }

  close() {
    this.currentCaseId = null;
    this.inspector.setDrawMode(false);
    document.getElementById("caseModalBackdrop")?.classList.add("hidden");
  }

  async refreshCurrent(preserveMediaTab = false) {
    if (!this.currentCaseId) return;
    const detail = await api.getCaseDetail(this.currentCaseId);
    this.currentDetail = detail;
    this.inspector.loadCase(detail, preserveMediaTab);
    this._renderMetadata(detail);
    this._renderCorrectionTab(detail);
    this._renderImgGenTab(detail);
  }

  _renderMetadata(detail) {
    const c = detail.case;
    const latest = detail.latest_run;

    document.getElementById("studioCaseCode").textContent = c.case_code;
    document.getElementById("studioBeneficiaryName").textContent = c.beneficiary_name;

    const badge = document.getElementById("studioStatusBadge");
    badge.className = `status-badge ${statusBadgeClass(c.classification_status)}`;
    badge.textContent = c.classification_status;

    const prov = document.getElementById("studioProviderBadge");
    if (latest) {
      if (latest.provider_type === "GEMINI_API_LIVE") prov.textContent = "IA: Gemini Multimodal Live";
      else if (latest.provider_type === "HUMAN_VISUAL_CORRECTION") prov.textContent = "Auditado: Corrección Manual BBox";
      else prov.textContent = "Motor: Mock Determinista Identificado";
    } else {
      prov.textContent = "En cola de análisis";
    }

    document.getElementById("detailBenName").textContent = c.beneficiary_name;
    document.getElementById("detailBenMeta").textContent = `Cédula: ${c.cedula} · Punto: ${c.department_point} · Fuente: ${c.source_origin}`;

    const linksHtml = [];
    if (c.drive_folder_url) {
      linksHtml.push(`<a href="${escapeHtml(c.drive_folder_url)}" target="_blank" rel="noopener">Carpeta Beneficiario Drive ↗</a>`);
    }
    if (c.document_link) {
      linksHtml.push(`<a href="${escapeHtml(c.document_link)}" target="_blank" rel="noopener">Acta / Documento Firmado ↗</a>`);
    }
    document.getElementById("detailDocLinks").innerHTML = linksHtml.join("");

    const confPct = Math.round((latest?.confidence_score ?? c.latest_confidence ?? 0) * 100);
    document.getElementById("detailRunVer").textContent = `#${c.current_run_version || 0}`;
    document.getElementById("detailConfidenceVal").textContent = `${confPct}%`;
    const bar = document.getElementById("detailConfidenceBar");
    bar.style.width = `${confPct}%`;
    bar.style.background = confPct >= 82 ? "#10b981" : confPct >= 60 ? "#f59e0b" : "#ef4444";

    const vf = latest?.visual_factors || {};
    document.getElementById("detailVisualFactors").innerHTML = `
      <span class="factor-chip">Ausencia asumida: <strong>NO</strong></span>
      <span class="factor-chip">Calidad: ${escapeHtml(vf.image_quality || "N/A")}</span>
      <span class="factor-chip">Oclusión: ${escapeHtml(vf.occlusion_status || "N/A")}</span>
      <span class="factor-chip">Ángulo: ${escapeHtml(vf.capture_angle || "N/A")}</span>
    `;

    document.getElementById("detailExplanationText").textContent =
      latest?.discrepancy_explanation || "Caso en espera de análisis visual.";
    document.getElementById("detailRecommendedAction").textContent =
      latest?.recommended_action || "Esperar procesamiento o ejecutar cola.";

    const matrixPanel = document.getElementById("coherenceMatrixPanel");
    if (matrixPanel) {
      const ca = vf.coherence_audit;
      if (ca && ca.pillars) {
        const iconMap = {
          fachada: "🏢",
          productos_servicios: "📦",
          maquinaria: "⚙️",
          personal: "👤",
          inter_photo: "🔗",
          anexos: "📎",
        };
        const badgeCls = (st) => {
          if (st === "CONFORME" || st === "COHERENTE") return "coh-ok";
          if (st === "DISCREPANCIA" || st === "INCONSISTENTE") return "coh-err";
          if (st === "NO_APLICA") return "coh-na";
          return "coh-warn";
        };
        const overallCls =
          ca.overall_coherence === "COHERENTE"
            ? "coh-ok"
            : ca.overall_coherence === "DISCREPANCIA_CRUZADA"
            ? "coh-err"
            : "coh-warn";
        const rowsHtml = Object.entries(ca.pillars)
          .map(
            ([key, p]) => `
            <div class="coh-card ${badgeCls(p.status)}">
              <div class="coh-card-head">
                <span class="coh-title">${iconMap[key] || "•"} ${escapeHtml(p.label)}</span>
                <span class="coh-pill ${badgeCls(p.status)}">${escapeHtml(p.status)}</span>
              </div>
              <div class="coh-qref">${escapeHtml(p.questions_range)}</div>
              <div class="coh-det">${escapeHtml(p.detail)}</div>
            </div>`
          )
          .join("");
        matrixPanel.innerHTML = `
          <div class="coh-header">
            <div>
              <strong>Matriz de Coherencia Cruzada (Fotos ↔ 186 Preguntas)</strong>
              <span class="coh-sub">${escapeHtml(ca.survey_questions_ref || "Formulario Caracterización")}</span>
            </div>
            <span class="coh-pill ${overallCls}">${escapeHtml(ca.overall_coherence)}</span>
          </div>
          <div class="coh-grid">${rowsHtml}</div>
        `;
      } else {
        matrixPanel.innerHTML = "";
      }
    }

    document.getElementById("detailExpectedList").innerHTML = (detail.expected_assets || [])
      .map(
        (ea) => `
        <div class="asset-pill-item">
          <div><strong>${escapeHtml(ea.raw_asset_name)}</strong> · Cant: <strong>${ea.expected_quantity}</strong></div>
          <div class="info-meta">
            Match Catálogo C: ${Math.round((ea.catalog_match_score || 0) * 100)}%
            ${ea.sheet_prior_observation ? ` · Nota: "${escapeHtml(ea.sheet_prior_observation)}"` : ""}
          </div>
        </div>
      `
      )
      .join("");

    const detItems = (latest?.detections || []).map(
      (d) => `
      <div class="asset-pill-item vis-${escapeHtml(d.visibility)}">
        <div>
          <strong>${escapeHtml(d.label)}</strong>
          <span class="mono-small">(${escapeHtml(d.visibility)} · ${Math.round((d.confidence || 0) * 100)}%)</span>
        </div>
        <div class="info-meta">${escapeHtml(d.note || "")}</div>
      </div>
    `
    );
    const unvItems = (latest?.unverified_elements || []).map(
      (u) => `
      <div class="asset-pill-item vis-UNVERIFIABLE">
        <div><strong>No verificado: ${escapeHtml(u.asset_name)}</strong></div>
        <div class="info-meta">Causa: ${escapeHtml(u.reason)}</div>
      </div>
    `
    );
    document.getElementById("detailDetectionsList").innerHTML =
      [...detItems, ...unvItems].join("") || `<div class="info-meta">Sin detecciones aún.</div>`;

    document.getElementById("detailRunsHistory").innerHTML =
      (detail.analysis_history || [])
        .map(
          (r) => `
        <div class="timeline-card">
          <div class="flex-between">
            <strong>Corrida #${r.run_version} · <span class="status-badge ${statusBadgeClass(r.resulting_status)}">${escapeHtml(r.resulting_status)}</span></strong>
            <span class="mono-small">Conf: ${Math.round(r.confidence_score * 100)}% · ${escapeHtml(r.provider_type)}</span>
          </div>
          <p style="margin-top:5px;">${escapeHtml(r.discrepancy_explanation)}</p>
          ${
            r.prompt_feedback_context
              ? `<div class="info-meta" style="margin-top:4px; color:#a5b4fc;">↳ Contexto: ${escapeHtml(r.prompt_feedback_context)}</div>`
              : ""
          }
        </div>
      `
        )
        .join("") || `<div class="info-meta">Sin corridas registradas.</div>`;

    document.getElementById("detailFeedbackHistory").innerHTML =
      (detail.feedback_history || [])
        .map(
          (fb) => `
        <div class="timeline-card">
          <div class="flex-between">
            <strong>${escapeHtml(fb.author_name)} <span class="mono-small">[${escapeHtml(fb.feedback_category)}]</span></strong>
            <span class="mono-small">Corrida #${fb.linked_run_version} · ${escapeHtml((fb.created_at || "").replace("T", " ").slice(0, 19))}</span>
          </div>
          <p style="margin-top:4px;">"${escapeHtml(fb.comment_text)}"</p>
        </div>
      `
        )
        .join("") || `<div class="info-meta">Sin observaciones humanas aún.</div>`;
  }

  _renderCorrectionTab(detail) {
    const c = detail.case;
    document.getElementById("corReportedTextInput").value = c.reported_free_text || "";

    const container = document.getElementById("corEditableAssetsContainer");
    container.innerHTML = (detail.expected_assets || [])
      .map(
        (ea) => `
        <div class="edit-asset-row" data-assetid="${escapeHtml(ea.id)}">
          <input type="text" class="input-text js-edit-aname" value="${escapeHtml(ea.raw_asset_name)}" title="Denominación del activo" />
          <input type="number" min="1" max="999" class="input-text js-edit-aqty" value="${ea.expected_quantity}" title="Cantidad" />
          <input type="text" class="input-text js-edit-aobs" value="${escapeHtml(ea.sheet_prior_observation || "")}" placeholder="Observación..." />
        </div>
      `
      )
      .join("");

    this._renderEditableBboxesList();

    const corHist = document.getElementById("detailCorrectionsHistory");
    corHist.innerHTML =
      (detail.corrections_history || [])
        .map(
          (cc) => `
        <div class="timeline-card">
          <div class="flex-between">
            <strong>${escapeHtml(cc.correction_type)} · <span class="mono-small">${escapeHtml(cc.actor_name)}</span></strong>
            <span class="mono-small">${escapeHtml((cc.created_at || "").replace("T", " ").slice(0, 19))}</span>
          </div>
          <p style="margin-top:4px;">${escapeHtml(cc.resolution_notes)}</p>
          <div class="info-meta">Estado resultante: <strong>${escapeHtml(cc.resulting_status)}</strong></div>
        </div>
      `
        )
        .join("") || `<div class="info-meta">Aún no se han aplicado correcciones sobre este caso.</div>`;
  }

  _renderEditableBboxesList() {
    const listEl = document.getElementById("editableBboxesList");
    if (!listEl) return;
    const dets = this.inspector.workingDetections || [];
    if (!dets.length) {
      listEl.innerHTML = `<div class="info-meta">Sin cajas activas. Haz clic en "✏️ Dibujar Caja" para trazar una sobre la foto.</div>`;
      return;
    }
    listEl.innerHTML = dets
      .map(
        (d, idx) => `
        <div class="asset-pill-item vis-${escapeHtml(d.visibility)} flex-between">
          <div>
            <strong>${escapeHtml(d.label)}</strong>
            <span class="mono-small"> [${d.bbox.join(", ")}] (${escapeHtml(d.visibility)})</span>
          </div>
          <button type="button" class="btn btn-ghost btn-xs js-del-bbox" data-bidx="${idx}">🗑 Quitar</button>
        </div>
      `
      )
      .join("");

    listEl.querySelectorAll(".js-del-bbox").forEach((btn) => {
      btn.addEventListener("click", async () => {
        this.inspector.removeDetectionAt(Number(btn.dataset.bidx));
        document.getElementById("drawModeHelperBar")?.classList.remove("hidden");
      });
    });
  }

  _renderImgGenTab(detail) {
    const goalSel = document.getElementById("imgGenGoalSelect");
    const promptArea = document.getElementById("imgGenPromptTextarea");
    const goal = goalSel?.value || "COMPARATIVA_DISCREPANCIA";
    if (promptArea && detail.suggested_prompts?.[goal]) {
      promptArea.value = detail.suggested_prompts[goal];
    }

    const gal = document.getElementById("caseIllustrativeGallery");
    const ills = detail.media?.illustrative_ai || [];
    if (!ills.length) {
      gal.innerHTML = `<div class="info-meta">Aún no hay imágenes generadas. Pulsa "✨ Hacer / Generar Imagen IA Ahora".</div>`;
      return;
    }

    gal.innerHTML = ills
      .map(
        (m, idx) => `
        <div class="ill-card-mini" data-illidx="${idx}">
          <img src="${escapeHtml(m.public_url)}" alt="Ilustración IA" />
          <div class="ill-card-mini-foot">
            <strong>⚠ ${escapeHtml(m.role_label)}</strong>
            <div>Clic para ampliar en visor izquierdo</div>
          </div>
        </div>
      `
      )
      .join("");

    gal.querySelectorAll(".ill-card-mini").forEach((card) => {
      card.addEventListener("click", () => {
        this.inspector.currentTab = "ILLUSTRATIVE";
        this.inspector.selectedMediaIndex = Number(card.dataset.illidx);
        this.inspector.render();
      });
    });
  }
}
