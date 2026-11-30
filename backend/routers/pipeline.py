import asyncio
import json
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from backend.database import db_session
from backend.models import IngestRequest
from backend.services.demo_seeder import seed_demo_dataset
from backend.services.queue_worker import worker_instance
from backend.services.sheets_connector import ingest_real_sheets_batch, probe_and_sync_sheets

router = APIRouter(prefix="/api/v1/pipeline", tags=["pipeline"])


@router.post("/ingest")
async def run_pipeline_ingestion(req: IngestRequest):
    try:
        if req.mode == "DEMO":
            with db_session() as conn:
                result = seed_demo_dataset(conn, reset_existing=True if req.reset_mode_data else True)
        else:
            result = await asyncio.to_thread(_ingest_real_sync, req)

        if req.auto_start_worker:
            await worker_instance.resume()
        await worker_instance.broadcast("pipeline_ingested", result)
        return {"ok": True, **result}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _ingest_real_sync(req: IngestRequest) -> dict:
    with db_session() as conn:
        return ingest_real_sheets_batch(
            conn,
            limit=req.limit,
            punto_filter=req.punto_filter,
            reset_existing=req.reset_mode_data,
        )


@router.post("/sync-sheets")
async def sync_google_sheets_live():
    def _sync():
        with db_session() as conn:
            return probe_and_sync_sheets(conn, force_cli_sync=True)

    diagnostics = await asyncio.to_thread(_sync)
    await worker_instance.broadcast("sheets_synced", {"sources": len(diagnostics)})
    return {"ok": True, "sources": diagnostics}


@router.post("/worker/pause")
async def pause_worker():
    state = await worker_instance.pause()
    return {"ok": True, **state}


@router.post("/worker/resume")
async def resume_worker():
    state = await worker_instance.resume()
    return {"ok": True, **state}


@router.post("/worker/retry-failed")
async def retry_failed_tasks(mode: Optional[str] = Query(default=None)):
    res = await worker_instance.retry_all_failed(mode=mode)
    return {"ok": True, **res}


@router.get("/queue")
def list_processing_queue(
    mode: Optional[str] = Query(default="DEMO"),
    queue_status: Optional[str] = Query(default=None),
):
    clauses = []
    params = []
    if mode and mode.upper() in ("DEMO", "ANALYSIS"):
        clauses.append("t.mode = ?")
        params.append(mode.upper())
    if queue_status and queue_status.upper() != "ALL":
        if queue_status.upper() == "RETRIED_HISTORY":
            clauses.append("t.retry_count > 0")
        else:
            clauses.append("t.queue_status = ?")
            params.append(queue_status.upper())

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT
            t.id AS task_id,
            t.case_id,
            t.mode,
            t.queue_status,
            t.priority,
            t.retry_count,
            t.current_stage,
            t.stage_progress_pct,
            t.last_error,
            t.queued_at,
            t.started_at,
            t.finished_at,
            c.case_code,
            c.classification_status,
            c.latest_confidence,
            c.current_run_version,
            b.cedula,
            b.full_name AS beneficiary_name,
            b.department_point
        FROM processing_tasks t
        JOIN reconciliation_cases c ON c.id = t.case_id
        JOIN beneficiaries b ON b.id = c.beneficiary_id
        {where_sql}
        ORDER BY
            CASE t.queue_status
                WHEN 'PROCESSING' THEN 0
                WHEN 'FAILED' THEN 1
                WHEN 'RETRIED' THEN 2
                WHEN 'PENDING' THEN 3
                WHEN 'IN_REVIEW' THEN 4
                ELSE 5
            END,
            t.queued_at DESC
    """
    with db_session() as conn:
        items = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    return {"worker_paused": worker_instance.is_paused, "items": items}


@router.get("/events")
async def pipeline_sse_events():
    queue = worker_instance.subscribe()

    async def event_generator():
        try:
            yield f"data: {json.dumps({'event': 'connected', 'paused': worker_instance.is_paused})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            worker_instance.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
