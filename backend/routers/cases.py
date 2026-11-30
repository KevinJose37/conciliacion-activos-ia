import csv
import io
import json
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse

from backend.config import STORAGE_DIR
from backend.database import db_session, log_audit, utc_now_iso
from backend.models import (
    BBoxCorrectionRequest,
    FeedbackCreateRequest,
    GenerateIllustrativeRequest,
    ReconcileCorrectionRequest,
    RequestEvidencePayload,
    RetryCaseRequest,
)
from backend.services.illustrative_builder import (
    build_default_discrepancy_prompt,
    generate_discrepancy_visual,
)
from backend.services.media_store import (
    register_local_media,
    verify_original_integrity,
)
from backend.services.normalizer import normalize_text
from backend.services.queue_worker import worker_instance

router = APIRouter(prefix="/api/v1/cases", tags=["cases"])


@router.get("")
def list_cases(
    mode: Optional[str] = Query(default="DEMO"),
    status: Optional[str] = Query(default=None),
    punto: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    review_only: bool = Query(default=False),
):
    clauses = []
    params = []

    if mode and mode.upper() in ("DEMO", "ANALYSIS"):
        clauses.append("c.mode = ?")
        params.append(mode.upper())
    if status and status not in ("TODOS", "ALL", ""):
        clauses.append("c.classification_status = ?")
        params.append(status)
    if punto and punto not in ("TODOS", "ALL", ""):
        clauses.append("b.department_point = ?")
        params.append(punto)
    if review_only:
        clauses.append(
            "(c.needs_human_review = 1 OR c.classification_status IN ('Pendiente de revisión', 'Coincidencia parcial', 'Posible discrepancia', 'No verificable', 'Requiere nueva evidencia'))"
        )
    if search and search.strip():
        q = f"%{search.strip()}%"
        clauses.append(
            "(b.cedula LIKE ? OR b.full_name LIKE ? OR c.case_code LIKE ? OR c.reported_free_text LIKE ? OR EXISTS (SELECT 1 FROM case_expected_assets ea WHERE ea.case_id = c.id AND ea.raw_asset_name LIKE ?))"
        )
        params.extend([q, q, q, q, q])

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT
            c.*,
            b.cedula,
            b.full_name AS beneficiary_name,
            b.department_point,
            b.drive_folder_url,
            t.queue_status,
            t.retry_count,
            t.last_error,
            (SELECT COUNT(*) FROM case_expected_assets ea WHERE ea.case_id = c.id) AS expected_distinct_items,
            (SELECT COALESCE(SUM(ea.expected_quantity), 0) FROM case_expected_assets ea WHERE ea.case_id = c.id) AS expected_total_units,
            (SELECT GROUP_CONCAT(ea.raw_asset_name, ' · ') FROM case_expected_assets ea WHERE ea.case_id = c.id) AS expected_assets_summary,
            (SELECT mf.local_rel_path FROM media_files mf WHERE mf.case_id = c.id AND mf.media_kind = 'ORIGINAL_EVIDENCE' LIMIT 1) AS thumb_rel_path,
            (SELECT mf.local_rel_path FROM media_files mf WHERE mf.case_id = c.id AND mf.media_kind = 'AI_ILLUSTRATIVE' ORDER BY mf.ingested_at DESC LIMIT 1) AS illustrative_rel_path,
            (SELECT COUNT(*) FROM media_files mf WHERE mf.case_id = c.id AND mf.media_kind = 'AI_ILLUSTRATIVE') AS illustrative_count,
            (SELECT COUNT(*) FROM case_corrections cc WHERE cc.case_id = c.id) AS corrections_count,
            (SELECT COUNT(*) FROM reviewer_feedback rf WHERE rf.case_id = c.id) AS feedback_count
        FROM reconciliation_cases c
        JOIN beneficiaries b ON b.id = c.beneficiary_id
        LEFT JOIN processing_tasks t ON t.case_id = c.id
        {where_sql}
        ORDER BY c.updated_at DESC, c.case_code ASC
    """
    with db_session() as conn:
        rows = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
    return {"items": rows, "total": len(rows)}


@router.get("/corrections/export-csv")
def export_corrections_csv(mode: Optional[str] = Query(default=None)):
    """Exporta planilla auditable CSV con todas las correcciones, subsanaciones e imágenes guía generadas."""
    clauses = []
    params = []
    if mode and mode.upper() in ("DEMO", "ANALYSIS"):
        clauses.append("c.mode = ?")
        params.append(mode.upper())
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT
                c.case_code,
                c.mode,
                b.cedula,
                b.full_name,
                b.department_point,
                c.classification_status,
                c.reported_free_text,
                (SELECT GROUP_CONCAT(ea.raw_asset_name || ' (x' || ea.expected_quantity || ')', ' | ')
                 FROM case_expected_assets ea WHERE ea.case_id = c.id) AS reconciled_assets,
                cc.correction_type,
                cc.actor_name,
                cc.resolution_notes,
                cc.created_at AS corrected_at,
                (SELECT COUNT(*) FROM media_files mf WHERE mf.case_id = c.id AND mf.media_kind = 'AI_ILLUSTRATIVE') AS ai_guides_count
            FROM reconciliation_cases c
            JOIN beneficiaries b ON b.id = c.beneficiary_id
            LEFT JOIN case_corrections cc ON cc.case_id = c.id
            {where_sql}
            ORDER BY cc.created_at DESC, c.case_code ASC
            """,
            tuple(params),
        ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Codigo_Caso",
            "Modo",
            "Cedula",
            "Beneficiario",
            "Punto",
            "Estado_Actual",
            "Reportado_Formulario",
            "Activos_Conciliados",
            "Tipo_Correccion",
            "Autor_Correccion",
            "Notas_Subsanacion",
            "Fecha_Correccion",
            "Imagenes_Guia_IA",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["case_code"],
                r["mode"],
                r["cedula"],
                r["full_name"],
                r["department_point"],
                r["classification_status"],
                r["reported_free_text"],
                r["reconciled_assets"],
                r["correction_type"] or "SIN_CORRECCION_APLICADA",
                r["actor_name"] or "",
                r["resolution_notes"] or "",
                r["corrected_at"] or "",
                r["ai_guides_count"],
            ]
        )

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="planilla_correcciones_conciliacion.csv"'},
    )


@router.get("/{case_id}")
def get_case_detail(case_id: str):
    with db_session() as conn:
        case_row = conn.execute(
            """
            SELECT c.*, b.cedula, b.full_name AS beneficiary_name, b.department_point, b.drive_folder_url
            FROM reconciliation_cases c
            JOIN beneficiaries b ON b.id = c.beneficiary_id
            WHERE c.id = ?
            """,
            (case_id,),
        ).fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Caso no encontrado")

        expected_assets = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ea.*, ca.display_name AS catalog_display_name, ca.ref_front_url, ca.local_ref_rel_path
                FROM case_expected_assets ea
                LEFT JOIN catalog_assets ca ON ca.id = ea.catalog_asset_id
                WHERE ea.case_id = ?
                """,
                (case_id,),
            ).fetchall()
        ]

        media_all = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM media_files WHERE case_id = ? ORDER BY ingested_at DESC",
                (case_id,),
            ).fetchall()
        ]

        runs_raw = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM analysis_runs WHERE case_id = ? ORDER BY run_version DESC",
                (case_id,),
            ).fetchall()
        ]

        feedback_list = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM reviewer_feedback WHERE case_id = ? ORDER BY created_at DESC",
                (case_id,),
            ).fetchall()
        ]

        corrections_raw = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM case_corrections WHERE case_id = ? ORDER BY created_at DESC",
                (case_id,),
            ).fetchall()
        ]

        task_row = conn.execute("SELECT * FROM processing_tasks WHERE case_id = ?", (case_id,)).fetchone()
        audit_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM audit_logs WHERE case_id = ? ORDER BY id DESC LIMIT 30",
                (case_id,),
            ).fetchall()
        ]

    originals = []
    references = []
    illustrative = []

    for m in media_all:
        item = {
            **m,
            "public_url": f"/media/{m['local_rel_path']}",
        }
        if m["media_kind"] == "ORIGINAL_EVIDENCE":
            item["integrity"] = verify_original_integrity(m["local_rel_path"], m["sha256_hash"])
            originals.append(item)
        elif m["media_kind"] == "REFERENCE_CATALOG":
            references.append(item)
        else:
            illustrative.append(item)

    # Mantener orden cronológico ascendente en originales y descendente (más reciente primero) en ilustrativas
    originals.reverse()

    runs = []
    for r in runs_raw:
        runs.append(
            {
                **r,
                "visual_factors": json.loads(r["visual_factors_json"] or "{}"),
                "detections": json.loads(r["detections_json"] or "[]"),
                "unverified_elements": json.loads(r["unverified_elements_json"] or "[]"),
            }
        )

    corrections = [
        {
            **cc,
            "before_snapshot": json.loads(cc["before_snapshot_json"] or "{}"),
            "after_snapshot": json.loads(cc["after_snapshot_json"] or "{}"),
        }
        for cc in corrections_raw
    ]

    case_dict = dict(case_row)
    suggested_prompts = {
        "ESCENA_ESPERADA": build_default_discrepancy_prompt(case_dict, expected_assets, "ESCENA_ESPERADA"),
        "COMPARATIVA_DISCREPANCIA": build_default_discrepancy_prompt(
            case_dict, expected_assets, "COMPARATIVA_DISCREPANCIA"
        ),
        "GUIA_TOMA_CAMPO": build_default_discrepancy_prompt(case_dict, expected_assets, "GUIA_TOMA_CAMPO"),
    }

    return {
        "case": case_dict,
        "task": dict(task_row) if task_row else None,
        "expected_assets": expected_assets,
        "media": {
            "originals": originals,
            "references": references,
            "illustrative_ai": illustrative,
        },
        "suggested_prompts": suggested_prompts,
        "latest_run": runs[0] if runs else None,
        "analysis_history": runs,
        "feedback_history": feedback_list,
        "corrections_history": corrections,
        "audit_trail": [{**a, "details": json.loads(a["details_json"] or "{}")} for a in audit_rows],
    }


@router.post("/{case_id}/corrections/bboxes")
async def save_manual_bbox_correction(case_id: str, req: BBoxCorrectionRequest):
    """
    Guarda correcciones manuales de bounding boxes dibujadas o editadas por el revisor
    generando una nueva versión en analysis_runs sin sobrescribir las anteriores.
    """
    now = utc_now_iso()
    with db_session() as conn:
        case_row = conn.execute("SELECT * FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Caso no encontrado")

        prev_run = conn.execute(
            "SELECT * FROM analysis_runs WHERE case_id = ? ORDER BY run_version DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        next_ver = (int(prev_run["run_version"]) if prev_run else 0) + 1
        before_dets = json.loads(prev_run["detections_json"] or "[]") if prev_run else []
        after_dets = [d.model_dump() for d in req.detections]

        target_status = req.new_status or case_row["classification_status"]
        is_closed = target_status in ("Verificado", "Revisado")

        conn.execute(
            """
            INSERT INTO analysis_runs (
                id, case_id, run_version, provider_type, model_name, prompt_feedback_context,
                resulting_status, confidence_score, visual_factors_json, detections_json,
                unverified_elements_json, discrepancy_explanation, recommended_action, duration_ms, created_at
            ) VALUES (?, ?, ?, 'HUMAN_VISUAL_CORRECTION', 'Editor-Manual-BBox', ?, ?, 0.98, ?, ?, '[]', ?, ?, 0, ?)
            """,
            (
                f"run_{uuid.uuid4().hex[:10]}",
                case_id,
                next_ver,
                req.resolution_notes,
                target_status,
                prev_run["visual_factors_json"] if prev_run else json.dumps({"absence_assumed": False}),
                json.dumps(after_dets, ensure_ascii=False),
                f"[Corrección Visual Humana]: {req.resolution_notes} ({len(after_dets)} objeto(s) delimitado(s)).",
                "Anotaciones visuales corregidas y auditadas por operador.",
                now,
            ),
        )

        conn.execute(
            """
            INSERT INTO case_corrections (
                id, case_id, correction_type, actor_name, before_snapshot_json,
                after_snapshot_json, resolution_notes, resulting_status, created_at
            ) VALUES (?, ?, 'BBOX_OVERRIDE', ?, ?, ?, ?, ?, ?)
            """,
            (
                f"cor_{uuid.uuid4().hex[:10]}",
                case_id,
                req.author_name,
                json.dumps({"detections": before_dets}, ensure_ascii=False),
                json.dumps({"detections": after_dets}, ensure_ascii=False),
                req.resolution_notes,
                target_status,
                now,
            ),
        )

        conn.execute(
            """
            UPDATE reconciliation_cases
            SET classification_status = ?,
                current_run_version = ?,
                latest_confidence = 0.98,
                needs_human_review = ?,
                pipeline_stage = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                target_status,
                next_ver,
                0 if is_closed else 1,
                "Resultado" if is_closed else "Revisión",
                now,
                case_id,
            ),
        )

        log_audit(
            conn,
            mode=case_row["mode"],
            case_id=case_id,
            case_code=case_row["case_code"],
            stage="Revisión",
            actor=req.author_name,
            event_type="MANUAL_BBOX_CORRECTION",
            message=f"Se guardaron {len(after_dets)} caja(s) delimitadora(s) manuales en Corrida #{next_ver}.",
        )

    await worker_instance.broadcast("case_updated", {"case_id": case_id})
    return {"ok": True, "run_version": next_ver, "detections_count": len(after_dets)}


@router.post("/{case_id}/corrections/reconcile")
async def apply_reconciliation_correction(case_id: str, req: ReconcileCorrectionRequest):
    """
    Ejecuta una acción formal de corrección/subsanación cuando existe una discrepancia:
    - Homologación de sinónimos (p. ej. GUADAÑADORA ↔ GUADAÑA)
    - Ajuste de cantidades/descripciones conciliadas con acta
    - Corrección de asociación errónea de cédula/formulario
    - Emisión de orden de subsanación acompañada opcionalmente de imagen guía IA
    """
    now = utc_now_iso()
    with db_session() as conn:
        case_row = conn.execute("SELECT * FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Caso no encontrado")

        before_assets = [
            dict(r) for r in conn.execute("SELECT * FROM case_expected_assets WHERE case_id = ?", (case_id,)).fetchall()
        ]
        before_snap = {
            "status": case_row["classification_status"],
            "reported_free_text": case_row["reported_free_text"],
            "assets": [
                {"id": a["id"], "name": a["raw_asset_name"], "qty": a["expected_quantity"], "obs": a["sheet_prior_observation"]}
                for a in before_assets
            ],
        }

        if req.updated_reported_text is not None:
            conn.execute(
                "UPDATE reconciliation_cases SET reported_free_text = ? WHERE id = ?",
                (req.updated_reported_text.strip(), case_id),
            )

        if req.adjusted_assets:
            for adj in req.adjusted_assets:
                conn.execute(
                    """
                    UPDATE case_expected_assets
                    SET raw_asset_name = ?,
                        normalized_asset_name = ?,
                        expected_quantity = ?,
                        sheet_prior_observation = ?
                    WHERE id = ? AND case_id = ?
                    """,
                    (
                        adj.raw_asset_name.strip(),
                        normalize_text(adj.raw_asset_name),
                        adj.expected_quantity,
                        adj.sheet_prior_observation.strip(),
                        adj.expected_asset_id,
                        case_id,
                    ),
                )

        after_assets = [
            dict(r) for r in conn.execute("SELECT * FROM case_expected_assets WHERE case_id = ?", (case_id,)).fetchall()
        ]
        after_snap = {
            "status": req.target_status,
            "reported_free_text": req.updated_reported_text
            if req.updated_reported_text is not None
            else case_row["reported_free_text"],
            "assets": [
                {"id": a["id"], "name": a["raw_asset_name"], "qty": a["expected_quantity"], "obs": a["sheet_prior_observation"]}
                for a in after_assets
            ],
        }

        is_closed = req.target_status in ("Revisado", "Verificado")
        req_ev = 1 if req.target_status == "Requiere nueva evidencia" or req.correction_action == "ORDEN_SUBSANACION_CAMPO" else 0

        conn.execute(
            """
            INSERT INTO case_corrections (
                id, case_id, correction_type, actor_name, before_snapshot_json,
                after_snapshot_json, resolution_notes, resulting_status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"cor_{uuid.uuid4().hex[:10]}",
                case_id,
                req.correction_action,
                req.author_name,
                json.dumps(before_snap, ensure_ascii=False),
                json.dumps(after_snap, ensure_ascii=False),
                req.resolution_notes.strip(),
                req.target_status,
                now,
            ),
        )

        conn.execute(
            """
            UPDATE reconciliation_cases
            SET classification_status = ?,
                pipeline_stage = ?,
                needs_human_review = ?,
                new_evidence_requested = CASE WHEN ? = 1 THEN 1 ELSE new_evidence_requested END,
                evidence_request_note = CASE WHEN ? = 1 THEN ? ELSE evidence_request_note END,
                updated_at = ?
            WHERE id = ?
            """,
            (
                req.target_status,
                "Resultado" if is_closed else "Revisión",
                0 if is_closed else 1,
                req_ev,
                req_ev,
                req.resolution_notes.strip(),
                now,
                case_id,
            ),
        )
        conn.execute(
            """
            UPDATE processing_tasks
            SET queue_status = ?, current_stage = ?, stage_progress_pct = ?
            WHERE case_id = ?
            """,
            (
                "PROCESSED" if is_closed else "IN_REVIEW",
                "Resultado" if is_closed else "Revisión",
                100 if is_closed else 94,
                case_id,
            ),
        )

        log_audit(
            conn,
            mode=case_row["mode"],
            case_id=case_id,
            case_code=case_row["case_code"],
            stage="Resultado" if is_closed else "Revisión",
            actor=req.author_name,
            event_type="CASE_CORRECTION_APPLIED",
            message=f"Corrección '{req.correction_action}' aplicada → Estado '{req.target_status}': {req.resolution_notes.strip()}",
        )

    generated_img = None
    if req.auto_generate_visual_guide:
        generated_img = await generate_illustrative_ai_card(
            case_id,
            GenerateIllustrativeRequest(
                generation_goal="COMPARATIVA_DISCREPANCIA",
                custom_prompt=req.resolution_notes.strip(),
                author_name=req.author_name,
            ),
        )

    await worker_instance.broadcast("case_updated", {"case_id": case_id})
    return {"ok": True, "status": req.target_status, "generated_visual": generated_img}


@router.post("/{case_id}/feedback")
async def add_case_feedback(case_id: str, req: FeedbackCreateRequest):
    now = utc_now_iso()
    with db_session() as conn:
        case_row = conn.execute("SELECT * FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Caso no encontrado")

        fb_id = f"fb_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO reviewer_feedback (
                id, case_id, linked_run_version, author_name, feedback_category,
                comment_text, decision_status_override, requested_new_evidence, triggered_reanalysis, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fb_id,
                case_id,
                case_row["current_run_version"],
                req.author_name,
                req.feedback_category,
                req.comment_text.strip(),
                req.decision_status_override or "",
                1 if req.request_new_evidence else 0,
                1 if req.trigger_retry_analysis else 0,
                now,
            ),
        )

        if req.decision_status_override and not req.trigger_retry_analysis:
            new_status = req.decision_status_override
            is_closed = new_status in ("Revisado", "Verificado")
            req_ev = 1 if (req.request_new_evidence or new_status == "Requiere nueva evidencia") else case_row["new_evidence_requested"]
            conn.execute(
                """
                UPDATE reconciliation_cases
                SET classification_status = ?,
                    pipeline_stage = ?,
                    needs_human_review = ?,
                    new_evidence_requested = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    new_status,
                    "Resultado" if is_closed else "Revisión",
                    0 if is_closed else 1,
                    req_ev,
                    now,
                    case_id,
                ),
            )
            conn.execute(
                """
                UPDATE processing_tasks
                SET queue_status = ?, current_stage = ?, stage_progress_pct = ?
                WHERE case_id = ?
                """,
                (
                    "PROCESSED" if is_closed else "IN_REVIEW",
                    "Resultado" if is_closed else "Revisión",
                    100 if is_closed else 92,
                    case_id,
                ),
            )
        elif req.request_new_evidence and not req.trigger_retry_analysis:
            conn.execute(
                """
                UPDATE reconciliation_cases
                SET classification_status = 'Requiere nueva evidencia',
                    new_evidence_requested = 1,
                    evidence_request_note = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (req.comment_text.strip(), now, case_id),
            )

        log_audit(
            conn,
            mode=case_row["mode"],
            case_id=case_id,
            case_code=case_row["case_code"],
            stage="Revisión",
            actor=req.author_name,
            event_type="REVIEWER_FEEDBACK_SAVED",
            message=(
                f"Feedback registrado ({req.feedback_category}): \"{req.comment_text.strip()}\""
                + (f" → Estado fijado: {req.decision_status_override}" if req.decision_status_override else "")
            ),
        )

    retry_info = None
    if req.trigger_retry_analysis:
        retry_info = await worker_instance.enqueue_case_retry(
            case_id,
            actor=req.author_name,
            reason=f"Re-análisis con feedback incorporado: {req.comment_text[:90]}",
        )
    else:
        await worker_instance.broadcast("case_updated", {"case_id": case_id})

    return {"ok": True, "feedback_id": fb_id, "retry": retry_info}


@router.post("/{case_id}/retry")
async def retry_case_analysis(case_id: str, req: RetryCaseRequest):
    try:
        res = await worker_instance.enqueue_case_retry(case_id, actor=req.author_name, reason=req.reason or "")
        return {"ok": True, **res}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{case_id}/request-evidence")
async def request_additional_evidence(case_id: str, payload: RequestEvidencePayload):
    now = utc_now_iso()
    with db_session() as conn:
        case_row = conn.execute("SELECT * FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Caso no encontrado")

        conn.execute(
            """
            UPDATE reconciliation_cases
            SET classification_status = 'Requiere nueva evidencia',
                new_evidence_requested = 1,
                evidence_request_note = ?,
                needs_human_review = 1,
                pipeline_stage = 'Revisión',
                updated_at = ?
            WHERE id = ?
            """,
            (payload.instructions.strip(), now, case_id),
        )
        conn.execute(
            """
            INSERT INTO reviewer_feedback (
                id, case_id, linked_run_version, author_name, feedback_category,
                comment_text, decision_status_override, requested_new_evidence, triggered_reanalysis, created_at
            ) VALUES (?, ?, ?, ?, 'ANGULO_INADECUADO', ?, 'Requiere nueva evidencia', 1, 0, ?)
            """,
            (
                f"fb_{uuid.uuid4().hex[:10]}",
                case_id,
                case_row["current_run_version"],
                payload.author_name,
                f"[Solicitud formal de nueva evidencia]: {payload.instructions.strip()}",
                now,
            ),
        )
        log_audit(
            conn,
            mode=case_row["mode"],
            case_id=case_id,
            case_code=case_row["case_code"],
            stage="Revisión",
            actor=payload.author_name,
            event_type="NEW_EVIDENCE_REQUESTED",
            message=f"Se solicitó nueva evidencia fotográfica: {payload.instructions.strip()}",
        )

    await worker_instance.broadcast("case_updated", {"case_id": case_id})
    return {"ok": True, "status": "Requiere nueva evidencia"}


@router.post("/{case_id}/upload-evidence")
async def upload_new_original_photo(
    case_id: str,
    file: UploadFile = File(...),
    role_label: str = Form(default="NUEVA_EVIDENCIA_CAMPO"),
    auto_reanalyze: bool = Form(default=True),
):
    with db_session() as conn:
        case_row = conn.execute("SELECT * FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Caso no encontrado")

        ext = Path(file.filename or "evidence.png").suffix.lower() or ".png"
        tmp_name = f"upload_{case_row['case_code'].lower()}_{uuid.uuid4().hex[:8]}{ext}"
        dst = STORAGE_DIR / "originals" / tmp_name
        content = await file.read()
        if len(content) < 200:
            raise HTTPException(status_code=400, detail="Archivo de imagen vacío o inválido")
        dst.write_bytes(content)

        saved = register_local_media(
            conn,
            src_path=dst,
            media_kind="ORIGINAL_EVIDENCE",
            role_label=role_label,
            case_id=case_id,
            target_filename=tmp_name,
        )
        conn.execute(
            "UPDATE reconciliation_cases SET new_evidence_requested = 0, updated_at = ? WHERE id = ?",
            (utc_now_iso(), case_id),
        )
        log_audit(
            conn,
            mode=case_row["mode"],
            case_id=case_id,
            case_code=case_row["case_code"],
            stage="Ingesta",
            event_type="ADDITIONAL_ORIGINAL_UPLOADED",
            message=f"Nueva fotografía original incorporada inalterada (SHA-256: {saved['sha256_hash'][:12]}...).",
        )

    if auto_reanalyze:
        await worker_instance.enqueue_case_retry(case_id, actor="Carga Evidencia", reason="Nueva fotografía adjuntada")
    return {"ok": True, "media": saved}


@router.post("/{case_id}/generate-illustrative")
async def generate_illustrative_ai_card(
    case_id: str,
    req: Optional[GenerateIllustrativeRequest] = None,
):
    """
    Genera una visualización ilustrativa o comparativa cuando un caso NO coincide:
    - Soporta estilos: ESCENA_ESPERADA, COMPARATIVA_DISCREPANCIA y GUIA_TOMA_CAMPO + prompt editable.
    - Si GEMINI_API_KEY está configurada, usa Gemini Imagen 3 en vivo; de lo contrario usa
      los renders generados por Antigravity y el compositor comparativo lado-a-lado.
    - Siempre sellada permanentemente como CONTENIDO GENERADO POR IA (NO EVIDENCIA).
    """
    payload = req or GenerateIllustrativeRequest()
    with db_session() as conn:
        case_row = conn.execute("SELECT * FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone()
        if not case_row:
            raise HTTPException(status_code=404, detail="Caso no encontrado")
        assets = [
            dict(r)
            for r in conn.execute("SELECT * FROM case_expected_assets WHERE case_id = ?", (case_id,)).fetchall()
        ]
        media_rows = [
            dict(r) for r in conn.execute("SELECT * FROM media_files WHERE case_id = ?", (case_id,)).fetchall()
        ]

    originals = [m for m in media_rows if m["media_kind"] == "ORIGINAL_EVIDENCE"]
    references = [m for m in media_rows if m["media_kind"] == "REFERENCE_CATALOG"]

    gen_result = generate_discrepancy_visual(
        case_row=dict(case_row),
        expected_assets=assets,
        originals=originals,
        references=references,
        goal=payload.generation_goal,
        custom_prompt=payload.custom_prompt,
    )

    media_id = f"med_{uuid.uuid4().hex[:12]}"
    now = utc_now_iso()
    role_tag = f"IA_{payload.generation_goal}"

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO media_files (
                id, case_id, catalog_asset_id, media_kind, is_ai_generated,
                permanent_disclaimer, role_label, source_url, local_rel_path,
                sha256_hash, width, height, file_size_bytes, ingested_at
            ) VALUES (?, ?, NULL, 'AI_ILLUSTRATIVE', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                media_id,
                case_id,
                gen_result["disclaimer"],
                role_tag,
                gen_result["prompt_used"][:250],
                gen_result["local_rel_path"],
                gen_result["sha256_hash"],
                gen_result["width"],
                gen_result["height"],
                gen_result["file_size_bytes"],
                now,
            ),
        )
        log_audit(
            conn,
            mode=case_row["mode"],
            case_id=case_id,
            case_code=case_row["case_code"],
            stage="Revisión",
            actor=payload.author_name,
            event_type="AI_ILLUSTRATIVE_GENERATED",
            message=f"Generada imagen ilustrativa '{payload.generation_goal}' ({gen_result['provider_used']}).",
        )

    await worker_instance.broadcast("case_updated", {"case_id": case_id})
    return {
        "ok": True,
        "media_id": media_id,
        "provider": gen_result["provider_used"],
        "goal": payload.generation_goal,
        "public_url": f"/media/{gen_result['local_rel_path']}",
    }
