import json
from typing import Optional
from fastapi import APIRouter, Query

from backend.config import settings
from backend.database import db_session
from backend.models import PIPELINE_STAGES_ORDER
from backend.services.queue_worker import worker_instance

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])


@router.get("/summary")
def get_dashboard_summary(mode: Optional[str] = Query(default="DEMO")):
    mode_clause = ""
    params: tuple = ()
    if mode and mode.upper() in ("DEMO", "ANALYSIS"):
        mode_clause = "WHERE c.mode = ?"
        params = (mode.upper(),)

    with db_session() as conn:
        cases = [
            dict(r)
            for r in conn.execute(f"SELECT c.* FROM reconciliation_cases c {mode_clause}", params).fetchall()
        ]

        if mode and mode.upper() in ("DEMO", "ANALYSIS"):
            m = mode.upper()
            total_beneficiaries = conn.execute(
                "SELECT COUNT(*) AS n FROM beneficiaries WHERE mode = ?", (m,)
            ).fetchone()["n"]
            total_expected_assets = conn.execute(
                """
                SELECT COALESCE(SUM(ea.expected_quantity), 0) AS n
                FROM case_expected_assets ea
                JOIN reconciliation_cases c ON c.id = ea.case_id
                WHERE c.mode = ?
                """,
                (m,),
            ).fetchone()["n"]
            photos_analyzed = conn.execute(
                """
                SELECT COUNT(mf.id) AS n
                FROM media_files mf
                JOIN reconciliation_cases c ON c.id = mf.case_id
                WHERE c.mode = ? AND mf.media_kind = 'ORIGINAL_EVIDENCE' AND c.current_run_version >= 1
                """,
                (m,),
            ).fetchone()["n"]
            total_original_photos = conn.execute(
                """
                SELECT COUNT(mf.id) AS n
                FROM media_files mf
                JOIN reconciliation_cases c ON c.id = mf.case_id
                WHERE c.mode = ? AND mf.media_kind = 'ORIGINAL_EVIDENCE'
                """,
                (m,),
            ).fetchone()["n"]
            tasks = [
                dict(r)
                for r in conn.execute("SELECT * FROM processing_tasks WHERE mode = ?", (m,)).fetchall()
            ]
            logs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM audit_logs WHERE mode IN (?, 'SYSTEM') ORDER BY id DESC LIMIT 35", (m,)
                ).fetchall()
            ]
        else:
            total_beneficiaries = conn.execute("SELECT COUNT(*) AS n FROM beneficiaries").fetchone()["n"]
            total_expected_assets = conn.execute(
                "SELECT COALESCE(SUM(expected_quantity), 0) AS n FROM case_expected_assets"
            ).fetchone()["n"]
            photos_analyzed = conn.execute(
                """
                SELECT COUNT(mf.id) AS n
                FROM media_files mf
                JOIN reconciliation_cases c ON c.id = mf.case_id
                WHERE mf.media_kind = 'ORIGINAL_EVIDENCE' AND c.current_run_version >= 1
                """
            ).fetchone()["n"]
            total_original_photos = conn.execute(
                "SELECT COUNT(id) AS n FROM media_files WHERE media_kind = 'ORIGINAL_EVIDENCE'"
            ).fetchone()["n"]
            tasks = [dict(r) for r in conn.execute("SELECT * FROM processing_tasks").fetchall()]
            logs = [dict(r) for r in conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 35").fetchall()]

        sources = [
            dict(r) for r in conn.execute("SELECT * FROM source_connections ORDER BY source_key ASC").fetchall()
        ]
        catalog_count = conn.execute("SELECT COUNT(*) AS n FROM catalog_assets").fetchone()["n"]

    status_counts = {
        "Verificado": 0,
        "Coincidencia parcial": 0,
        "No verificable": 0,
        "Posible discrepancia": 0,
        "Pendiente de revisión": 0,
        "Requiere nueva evidencia": 0,
        "Revisado": 0,
    }
    for c in cases:
        st = c["classification_status"]
        status_counts[st] = status_counts.get(st, 0) + 1

    queue_counts = {
        "PENDING": 0,
        "PROCESSING": 0,
        "PROCESSED": 0,
        "FAILED": 0,
        "IN_REVIEW": 0,
        "RETRIED": 0,
    }
    total_retries = 0
    for t in tasks:
        qs = t["queue_status"]
        queue_counts[qs] = queue_counts.get(qs, 0) + 1
        if t["retry_count"] > 0:
            total_retries += 1

    total_cases = len(cases)
    processed_cases = sum(1 for c in cases if c["current_run_version"] >= 1)
    verified_kpi = status_counts["Verificado"] + status_counts["Revisado"]
    discrepancies_kpi = status_counts["Posible discrepancia"] + status_counts["Coincidencia parcial"]
    pending_review_kpi = sum(
        1
        for c in cases
        if c["classification_status"] in ("Pendiente de revisión", "Coincidencia parcial", "Posible discrepancia")
    )
    req_evidence_kpi = sum(
        1
        for c in cases
        if c["classification_status"] in ("Requiere nueva evidencia", "No verificable")
        or c["new_evidence_requested"] == 1
    )

    # Construir métricas detalladas de las 8 etapas del Pipeline Visual
    sources_errors = sum(1 for s in sources if s["http_status"] >= 400)
    failed_tasks = queue_counts["FAILED"]
    active_processing = queue_counts["PROCESSING"]

    stage_descriptions = {
        "Fuentes": "Conexión Google Sheets (A, B, C y FOTO)",
        "Ingesta": "Lectura de registros y caché SHA-256",
        "Normalización": "Limpieza de cédulas, cantidades y textos",
        "Cruce de datos": "Asociación Cédula ↔ Activos ↔ Catálogo",
        "Análisis visual": "Detección objetos, oclusión y calidad",
        "Validación": "Reglas no-punitivas y score de confianza",
        "Revisión": "Cola humana y feedback contextual",
        "Resultado": "Casos cerrados e historial auditable",
    }

    pipeline_stages = [
        {
            "index": 1,
            "name": "Fuentes",
            "description": stage_descriptions["Fuentes"],
            "volume": len(sources),
            "progress_pct": 100 if sources else 0,
            "errors": sources_errors,
            "status": "WARNING" if sources_errors else ("COMPLETED" if sources else "IDLE"),
        },
        {
            "index": 2,
            "name": "Ingesta",
            "description": stage_descriptions["Ingesta"],
            "volume": total_cases,
            "progress_pct": 100 if total_cases > 0 else 0,
            "errors": 0,
            "status": "COMPLETED" if total_cases > 0 else "IDLE",
        },
        {
            "index": 3,
            "name": "Normalización",
            "description": stage_descriptions["Normalización"],
            "volume": total_cases,
            "progress_pct": 100 if total_cases > 0 else 0,
            "errors": 0,
            "status": "COMPLETED" if total_cases > 0 else "IDLE",
        },
        {
            "index": 4,
            "name": "Cruce de datos",
            "description": stage_descriptions["Cruce de datos"],
            "volume": total_expected_assets,
            "progress_pct": 100 if total_cases > 0 else 0,
            "errors": 0,
            "status": "COMPLETED" if total_cases > 0 else "IDLE",
        },
        {
            "index": 5,
            "name": "Análisis visual",
            "description": stage_descriptions["Análisis visual"],
            "volume": photos_analyzed,
            "progress_pct": round((processed_cases / total_cases) * 100) if total_cases else 0,
            "errors": failed_tasks,
            "status": "ACTIVE"
            if active_processing > 0
            else ("ERROR" if failed_tasks > 0 else ("COMPLETED" if processed_cases == total_cases and total_cases > 0 else "PENDING")),
        },
        {
            "index": 6,
            "name": "Validación",
            "description": stage_descriptions["Validación"],
            "volume": processed_cases,
            "progress_pct": round((processed_cases / total_cases) * 100) if total_cases else 0,
            "errors": 0,
            "status": "ACTIVE" if active_processing > 0 else ("COMPLETED" if processed_cases > 0 else "IDLE"),
        },
        {
            "index": 7,
            "name": "Revisión",
            "description": stage_descriptions["Revisión"],
            "volume": queue_counts["IN_REVIEW"],
            "progress_pct": round(((total_cases - queue_counts["IN_REVIEW"]) / total_cases) * 100) if total_cases else 0,
            "errors": 0,
            "status": "REVIEW_NEEDED" if queue_counts["IN_REVIEW"] > 0 else ("COMPLETED" if total_cases > 0 else "IDLE"),
        },
        {
            "index": 8,
            "name": "Resultado",
            "description": stage_descriptions["Resultado"],
            "volume": verified_kpi,
            "progress_pct": round((verified_kpi / total_cases) * 100) if total_cases else 0,
            "errors": 0,
            "status": "COMPLETED" if verified_kpi > 0 else "IDLE",
        },
    ]

    return {
        "active_mode": mode or "ALL",
        "kpis": {
            "total_records_processed": processed_cases,
            "total_cases_ingested": total_cases,
            "total_beneficiaries": total_beneficiaries,
            "total_registered_assets": total_expected_assets,
            "catalog_reference_items": catalog_count,
            "photos_analyzed": photos_analyzed,
            "total_original_photos": total_original_photos,
            "verified_cases": verified_kpi,
            "potential_discrepancies": discrepancies_kpi,
            "pending_review_cases": pending_review_kpi,
            "requires_new_evidence_cases": req_evidence_kpi,
        },
        "status_breakdown": status_counts,
        "queue_metrics": {
            "pending": queue_counts["PENDING"],
            "processing": queue_counts["PROCESSING"],
            "processed": queue_counts["PROCESSED"],
            "failed": queue_counts["FAILED"],
            "in_review": queue_counts["IN_REVIEW"],
            "retried_queue": queue_counts["RETRIED"],
            "total_retried_tasks": total_retries,
            "worker_paused": worker_instance.is_paused,
        },
        "pipeline_stages": pipeline_stages,
        "source_connections": sources,
        "ai_service": settings.public_ai_status(),
        "recent_logs": [
            {
                **lg,
                "details": json.loads(lg["details_json"] or "{}"),
            }
            for lg in logs
        ],
    }


@router.get("/points")
def get_available_points():
    return {
        "points": [
            "TODOS",
            "CORDOBA 2",
            "SUCRE",
            "CORDOBA",
            "GIRON",
            "SOCORRO",
            "BARRANCABERMEJA",
            "VELEZ",
            "SAN GIL",
        ]
    }
