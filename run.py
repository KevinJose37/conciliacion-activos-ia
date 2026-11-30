from contextlib import asynccontextmanager
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import FRONTEND_DIR, STORAGE_DIR, settings
from backend.database import db_session, init_db, utc_now_iso
from backend.routers import cases, dashboard, pipeline, settings as settings_router
from backend.services.demo_seeder import seed_demo_dataset
from backend.services.illustrative_builder import generate_discrepancy_visual
from backend.services.queue_worker import HUMAN_REVIEW_STATES, worker_instance
from backend.services.sheets_connector import load_catalog_from_fuente_c, probe_and_sync_sheets
import uuid


def _backfill_discrepancy_visuals() -> None:
    """Asegura que todo caso discrepante existente cuente con su lámina visual comparativa IA."""
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT c.*
            FROM reconciliation_cases c
            WHERE c.classification_status IN ('Coincidencia parcial', 'No verificable', 'Posible discrepancia', 'Pendiente de revisión', 'Requiere nueva evidencia')
              AND NOT EXISTS (
                  SELECT 1 FROM media_files mf WHERE mf.case_id = c.id AND mf.media_kind = 'AI_ILLUSTRATIVE'
              )
            """
        ).fetchall()

        now = utc_now_iso()
        for r in rows:
            cid = r["id"]
            assets = [dict(x) for x in conn.execute("SELECT * FROM case_expected_assets WHERE case_id = ?", (cid,)).fetchall()]
            medias = [dict(x) for x in conn.execute("SELECT * FROM media_files WHERE case_id = ?", (cid,)).fetchall()]
            origs = [m for m in medias if m["media_kind"] == "ORIGINAL_EVIDENCE"]
            refs = [m for m in medias if m["media_kind"] == "REFERENCE_CATALOG"]
            try:
                gen = generate_discrepancy_visual(
                    case_row=dict(r),
                    expected_assets=assets,
                    originals=origs,
                    references=refs,
                    goal="ESCENA_ESPERADA",
                )
                conn.execute(
                    """
                    INSERT INTO media_files (
                        id, case_id, catalog_asset_id, media_kind, is_ai_generated,
                        permanent_disclaimer, role_label, source_url, local_rel_path,
                        sha256_hash, width, height, file_size_bytes, ingested_at
                    ) VALUES (?, ?, NULL, 'AI_ILLUSTRATIVE', 1, ?, 'ESCENA_CORREGIDA_CON_IA', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"med_{uuid.uuid4().hex[:12]}",
                        cid,
                        gen["disclaimer"],
                        gen["prompt_used"][:250],
                        gen["local_rel_path"],
                        gen["sha256_hash"],
                        gen["width"],
                        gen["height"],
                        gen["file_size_bytes"],
                        now,
                    ),
                )
            except Exception:
                pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with db_session() as conn:
        probe_and_sync_sheets(conn, force_cli_sync=False)
        load_catalog_from_fuente_c(conn)
        existing_demo = conn.execute("SELECT COUNT(*) AS n FROM reconciliation_cases WHERE mode = 'DEMO'").fetchone()["n"]
        if existing_demo == 0:
            seed_demo_dataset(conn, reset_existing=False)

    _backfill_discrepancy_visuals()
    worker_instance.start()
    yield
    await worker_instance.stop()


app = FastAPI(
    title="VerifIA — Pipeline Inteligente de Conciliación de Activos y Verificación Fotográfica",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(dashboard.router)
app.include_router(pipeline.router)
app.include_router(cases.router)
app.include_router(settings_router.router)

app.mount("/media", StaticFiles(directory=str(STORAGE_DIR)), name="media")
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


if __name__ == "__main__":
    uvicorn.run("run:app", host=settings.app_host, port=settings.app_port, reload=False)
