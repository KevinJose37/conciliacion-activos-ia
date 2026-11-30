import asyncio
import json
import uuid
from typing import Any

from backend.config import settings
from backend.database import db_session, log_audit, utc_now_iso
from backend.services.illustrative_builder import generate_discrepancy_visual
from backend.services.vision_service import run_visual_reconciliation

HUMAN_REVIEW_STATES = {
    "Coincidencia parcial",
    "No verificable",
    "Posible discrepancia",
    "Pendiente de revisión",
    "Requiere nueva evidencia",
}


class PipelineQueueWorker:
    """
    Worker asíncrono para procesamiento de la cola de conciliación.
    Soporta: Pausar, Reanudar, Reintentar tarea individual (con historial inmutable),
    Reintentar fallidos y transmisión de eventos en tiempo real vía SSE.
    """

    def __init__(self) -> None:
        self._paused: bool = False
        self._running_loop: bool = False
        self._task: asyncio.Task | None = None
        self._subscribers: set[asyncio.Queue] = set()
        self.active_mode_filter: str | None = None
        self.processed_since_boot: int = 0
        self.failed_since_boot: int = 0

    @property
    def is_paused(self) -> bool:
        return self._paused

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        dead = []
        msg = {"event": event_type, "timestamp": utc_now_iso(), "data": payload}
        for q in self._subscribers:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running_loop = True
            self._task = asyncio.create_task(self._worker_loop())

    async def stop(self) -> None:
        self._running_loop = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def pause(self) -> dict[str, Any]:
        self._paused = True
        with db_session() as conn:
            log_audit(conn, stage="Análisis visual", event_type="WORKER_PAUSED", message="Cola de procesamiento pausada por el usuario.")
        await self.broadcast("worker_state", {"paused": True})
        return {"paused": True}

    async def resume(self) -> dict[str, Any]:
        self._paused = False
        self.start()
        with db_session() as conn:
            log_audit(conn, stage="Análisis visual", event_type="WORKER_RESUMED", message="Cola de procesamiento reanudada.")
        await self.broadcast("worker_state", {"paused": False})
        return {"paused": False}

    async def enqueue_case_retry(self, case_id: str, actor: str = "Revisor", reason: str = "") -> dict[str, Any]:
        """Re-encola un caso incrementando retry_count SIN sobrescribir análisis previos."""
        now = utc_now_iso()
        with db_session() as conn:
            case_row = conn.execute("SELECT id, case_code, mode FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone()
            if not case_row:
                raise ValueError("Caso no encontrado")

            # Limpiar bandera de fallo simulado para que en el reintento complete satisfactoriamente
            conn.execute(
                """
                UPDATE reconciliation_cases
                SET simulate_transient_failure = 0, pipeline_stage = 'Análisis visual', updated_at = ?
                WHERE id = ?
                """,
                (now, case_id),
            )
            conn.execute(
                """
                UPDATE processing_tasks
                SET queue_status = 'RETRIED',
                    retry_count = retry_count + 1,
                    current_stage = 'Análisis visual',
                    stage_progress_pct = 55,
                    last_error = '',
                    queued_at = ?
                WHERE case_id = ?
                """,
                (now, case_id),
            )
            log_audit(
                conn,
                mode=case_row["mode"],
                case_id=case_id,
                case_code=case_row["case_code"],
                stage="Análisis visual",
                event_type="TASK_RETRIED",
                actor=actor,
                message=f"Tarea re-encolada para nueva corrida con historial intacto. Motivo: {reason or 'Re-evaluación contextualizada'}",
            )

        self._paused = False
        self.start()
        await self.broadcast("task_retried", {"case_id": case_id})
        return {"case_id": case_id, "queued_status": "RETRIED"}

    async def retry_all_failed(self, mode: str | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        with db_session() as conn:
            if mode and mode in ("DEMO", "ANALYSIS"):
                failed_rows = conn.execute(
                    "SELECT case_id FROM processing_tasks WHERE queue_status = 'FAILED' AND mode = ?",
                    (mode,),
                ).fetchall()
            else:
                failed_rows = conn.execute(
                    "SELECT case_id FROM processing_tasks WHERE queue_status = 'FAILED'"
                ).fetchall()

            ids = [r["case_id"] for r in failed_rows]
            for cid in ids:
                conn.execute(
                    "UPDATE reconciliation_cases SET simulate_transient_failure = 0, updated_at = ? WHERE id = ?",
                    (now, cid),
                )
                conn.execute(
                    """
                    UPDATE processing_tasks
                    SET queue_status = 'RETRIED', retry_count = retry_count + 1,
                        current_stage = 'Análisis visual', stage_progress_pct = 55, last_error = '', queued_at = ?
                    WHERE case_id = ?
                    """,
                    (now, cid),
                )
            if ids:
                log_audit(
                    conn,
                    mode=mode or "SYSTEM",
                    stage="Análisis visual",
                    event_type="BULK_RETRY_FAILED",
                    message=f"Se re-encolaron {len(ids)} tarea(s) fallida(s).",
                )
        self._paused = False
        self.start()
        await self.broadcast("bulk_retry", {"count": len(ids)})
        return {"retried_count": len(ids)}

    async def _worker_loop(self) -> None:
        step_sleep = max(0.15, settings.worker_step_delay_ms / 1000.0)
        while self._running_loop:
            if self._paused:
                await asyncio.sleep(0.4)
                continue

            next_task = self._claim_next_task()
            if not next_task:
                await asyncio.sleep(0.5)
                continue

            await self._process_single_task(next_task, step_sleep)

    def _claim_next_task(self) -> dict[str, Any] | None:
        now = utc_now_iso()
        with db_session() as conn:
            row = conn.execute(
                """
                SELECT t.id AS task_id, t.case_id, t.mode, t.queue_status, t.retry_count
                FROM processing_tasks t
                WHERE t.queue_status IN ('PENDING', 'RETRIED')
                ORDER BY CASE WHEN t.queue_status = 'RETRIED' THEN 0 ELSE 1 END, t.priority ASC, t.queued_at ASC
                LIMIT 1
                """
            ).fetchone()
            if not row:
                return None

            was_retried = row["queue_status"] == "RETRIED" or row["retry_count"] > 0
            conn.execute(
                """
                UPDATE processing_tasks
                SET queue_status = 'PROCESSING', current_stage = 'Análisis visual', stage_progress_pct = 65, started_at = ?
                WHERE id = ?
                """,
                (now, row["task_id"]),
            )
            conn.execute(
                "UPDATE reconciliation_cases SET pipeline_stage = 'Análisis visual', updated_at = ? WHERE id = ?",
                (now, row["case_id"]),
            )
            return {
                "task_id": row["task_id"],
                "case_id": row["case_id"],
                "mode": row["mode"],
                "was_retried": was_retried,
                "retry_count": row["retry_count"],
            }

    async def _process_single_task(self, task_info: dict[str, Any], step_sleep: float) -> None:
        case_id = task_info["case_id"]
        task_id = task_info["task_id"]

        await self.broadcast(
            "task_progress",
            {"case_id": case_id, "queue_status": "PROCESSING", "stage": "Análisis visual", "pct": 68},
        )
        await asyncio.sleep(step_sleep)

        # Cargar contexto completo del caso
        with db_session() as conn:
            case_row = dict(conn.execute("SELECT * FROM reconciliation_cases WHERE id = ?", (case_id,)).fetchone())
            if case_row.get("simulate_transient_failure") == 1:
                err_msg = "Timeout simulado de lectura de stream fotográfico (presiona 'Reintentar' para recuperar con trazabilidad)."
                now = utc_now_iso()
                conn.execute(
                    """
                    UPDATE processing_tasks
                    SET queue_status = 'FAILED', current_stage = 'Análisis visual', stage_progress_pct = 65,
                        last_error = ?, finished_at = ?
                    WHERE id = ?
                    """,
                    (err_msg, now, task_id),
                )
                log_audit(
                    conn,
                    mode=case_row["mode"],
                    case_id=case_id,
                    case_code=case_row["case_code"],
                    stage="Análisis visual",
                    level="ERROR",
                    event_type="TASK_FAILED",
                    message=err_msg,
                )
                self.failed_since_boot += 1
                await self.broadcast("task_failed", {"case_id": case_id, "error": err_msg})
                return

            expected_assets = [
                dict(r)
                for r in conn.execute("SELECT * FROM case_expected_assets WHERE case_id = ?", (case_id,)).fetchall()
            ]
            media_rows = [
                dict(r) for r in conn.execute("SELECT * FROM media_files WHERE case_id = ?", (case_id,)).fetchall()
            ]
            feedback_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM reviewer_feedback WHERE case_id = ? ORDER BY created_at ASC", (case_id,)
                ).fetchall()
            ]
            max_ver_row = conn.execute(
                "SELECT COALESCE(MAX(run_version), 0) AS max_v FROM analysis_runs WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            next_run_version = int(max_ver_row["max_v"]) + 1

        originals = [m for m in media_rows if m["media_kind"] == "ORIGINAL_EVIDENCE"]
        references = [m for m in media_rows if m["media_kind"] == "REFERENCE_CATALOG"]

        # Ejecutar análisis visual en hilo aparte para no bloquear el event loop
        analysis = await asyncio.to_thread(
            run_visual_reconciliation,
            case_row=case_row,
            expected_assets=expected_assets,
            original_media=originals,
            reference_media=references,
            feedback_rows=feedback_rows,
        )

        # Etapa 6: Validación
        with db_session() as conn:
            conn.execute(
                "UPDATE processing_tasks SET current_stage = 'Validación', stage_progress_pct = 85 WHERE id = ?",
                (task_id,),
            )
            conn.execute(
                "UPDATE reconciliation_cases SET pipeline_stage = 'Validación', updated_at = ? WHERE id = ?",
                (utc_now_iso(), case_id),
            )
        await self.broadcast("task_progress", {"case_id": case_id, "queue_status": "PROCESSING", "stage": "Validación", "pct": 85})
        await asyncio.sleep(step_sleep * 0.6)

        resulting_status = analysis["resulting_status"]
        needs_review = 1 if (resulting_status in HUMAN_REVIEW_STATES or analysis["confidence_score"] < 0.80) else 0
        req_new_ev = 1 if resulting_status in ("No verificable", "Requiere nueva evidencia") else 0
        final_stage = "Revisión" if needs_review else "Resultado"
        final_queue_status = "IN_REVIEW" if needs_review else "PROCESSED"

        # Cuando un caso NO coincide, generar automáticamente la imagen comparativa / escena esperada IA
        has_illustrative = any(m["media_kind"] == "AI_ILLUSTRATIVE" for m in media_rows)
        auto_gen_media = None
        if needs_review and not has_illustrative:
            try:
                case_for_gen = {**case_row, "classification_status": resulting_status}
                auto_gen_media = await asyncio.to_thread(
                    generate_discrepancy_visual,
                    case_row=case_for_gen,
                    expected_assets=expected_assets,
                    originals=originals,
                    references=references,
                    goal="COMPARATIVA_DISCREPANCIA",
                )
            except Exception:
                auto_gen_media = None

        now = utc_now_iso()
        with db_session() as conn:
            # INSERTAR NUEVA CORRIDA INMUTABLE (JAMÁS SOBRESCRIBE ANTERIORES)
            conn.execute(
                """
                INSERT INTO analysis_runs (
                    id, case_id, run_version, provider_type, model_name, prompt_feedback_context,
                    resulting_status, confidence_score, visual_factors_json, detections_json,
                    unverified_elements_json, discrepancy_explanation, recommended_action, duration_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"run_{uuid.uuid4().hex[:10]}",
                    case_id,
                    next_run_version,
                    analysis["provider_type"],
                    analysis["model_name"],
                    analysis.get("prompt_feedback_context", ""),
                    resulting_status,
                    analysis["confidence_score"],
                    json.dumps(analysis["visual_factors"], ensure_ascii=False),
                    json.dumps(analysis["detections"], ensure_ascii=False),
                    json.dumps(analysis["unverified_elements"], ensure_ascii=False),
                    analysis["discrepancy_explanation"],
                    analysis["recommended_action"],
                    analysis["duration_ms"],
                    now,
                ),
            )

            conn.execute(
                """
                UPDATE reconciliation_cases
                SET classification_status = ?,
                    pipeline_stage = ?,
                    latest_confidence = ?,
                    current_run_version = ?,
                    needs_human_review = ?,
                    new_evidence_requested = CASE WHEN ? = 1 THEN 1 ELSE new_evidence_requested END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    resulting_status,
                    final_stage,
                    analysis["confidence_score"],
                    next_run_version,
                    needs_review,
                    req_new_ev,
                    now,
                    case_id,
                ),
            )

            conn.execute(
                """
                UPDATE processing_tasks
                SET queue_status = ?, current_stage = ?, stage_progress_pct = ?, last_error = '', finished_at = ?
                WHERE id = ?
                """,
                (
                    final_queue_status,
                    final_stage,
                    92 if needs_review else 100,
                    now,
                    task_id,
                ),
            )

            log_audit(
                conn,
                mode=case_row["mode"],
                case_id=case_id,
                case_code=case_row["case_code"],
                stage=final_stage,
                event_type="ANALYSIS_RUN_COMPLETED",
                message=(
                    f"Corrida #{next_run_version} completada ({analysis['provider_type']}): "
                    f"Estado='{resulting_status}', Confianza={int(analysis['confidence_score'] * 100)}%."
                ),
                details={
                    "run_version": next_run_version,
                    "status": resulting_status,
                    "confidence": analysis["confidence_score"],
                    "used_prior_feedback": bool(analysis.get("prompt_feedback_context")),
                },
            )

            if auto_gen_media:
                conn.execute(
                    """
                    INSERT INTO media_files (
                        id, case_id, catalog_asset_id, media_kind, is_ai_generated,
                        permanent_disclaimer, role_label, source_url, local_rel_path,
                        sha256_hash, width, height, file_size_bytes, ingested_at
                    ) VALUES (?, ?, NULL, 'AI_ILLUSTRATIVE', 1, ?, 'IA_COMPARATIVA_DISCREPANCIA', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"med_{uuid.uuid4().hex[:12]}",
                        case_id,
                        auto_gen_media["disclaimer"],
                        auto_gen_media["prompt_used"][:250],
                        auto_gen_media["local_rel_path"],
                        auto_gen_media["sha256_hash"],
                        auto_gen_media["width"],
                        auto_gen_media["height"],
                        auto_gen_media["file_size_bytes"],
                        now,
                    ),
                )
                log_audit(
                    conn,
                    mode=case_row["mode"],
                    case_id=case_id,
                    case_code=case_row["case_code"],
                    stage="Revisión",
                    event_type="AUTO_DISCREPANCY_IMAGE_READY",
                    message="Lámina visual comparativa IA (Observado vs. Esperado) generada automáticamente para la discrepancia.",
                )

        self.processed_since_boot += 1
        await self.broadcast(
            "task_completed",
            {
                "case_id": case_id,
                "case_code": case_row["case_code"],
                "run_version": next_run_version,
                "status": resulting_status,
                "queue_status": final_queue_status,
                "confidence": analysis["confidence_score"],
            },
        )


worker_instance = PipelineQueueWorker()
