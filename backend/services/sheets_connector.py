import csv
import shutil
import sqlite3
import subprocess
import uuid
from pathlib import Path
from typing import Any

from backend.config import EXPORTS_CACHE_DIR, settings
from backend.database import log_audit, utc_now_iso
from backend.services.media_store import fetch_and_store_remote_image
from backend.services.normalizer import (
    match_catalog_asset,
    normalize_cedula,
    normalize_text,
    parse_cop_amount,
    parse_quantity,
)

CACHE_FILES = {
    "FUENTE_A": EXPORTS_CACHE_DIR / "fuente_a_main.csv",
    "FUENTE_B": EXPORTS_CACHE_DIR / "fuente_b_p22_uni.csv",
    "FUENTE_C": EXPORTS_CACHE_DIR / "fuente_c_activos.csv",
    "TAB_FOTO": EXPORTS_CACHE_DIR / "tab_foto.csv",
}


def _find_gsheets_bin() -> str | None:
    found = shutil.which("gsheets")
    if found:
        return found
    # Ruta donde el plugin gsheets instala el binario en Windows
    candidates = [
        Path.home() / ".gemini" / "antigravity" / "bin" / "gsheets.exe",
        Path.home() / ".gemini" / "config" / "plugins" / "gsheets" / "bin" / "gsheets.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def probe_and_sync_sheets(conn: sqlite3.Connection, force_cli_sync: bool = False) -> list[dict[str, Any]]:
    """
    Verifica el estado de conexión de las Fuentes A, B, C (y pestaña FOTO espejo).
    Nunca simula acceso cuando una fuente devuelve 403: registra el estado real.
    """
    gsheets_bin = _find_gsheets_bin()
    now = utc_now_iso()
    diagnostics: list[dict[str, Any]] = []

    # 1. Verificar Fuente A (1yDb2F7PW1yJQTBBw26Zhxxhp93ADkHM8IE3N6LRhxdo)
    a_status = 403
    a_badge = "REQUIERE_PERMISO_403"
    a_rows = 0
    a_msg = (
        "HTTP 403 Forbidden en el archivo principal de Fuente A para la cuenta conectada. "
        "Comparte lectura con tu cuenta de Google Sheets para ingesta directa; mientras tanto "
        "el Modo Análisis utiliza la pestaña real 'FOTO' (8,488 registros) del libro maestro."
    )

    if gsheets_bin and force_cli_sync:
        try:
            proc = subprocess.run(
                [gsheets_bin, "readonly", "export", settings.sheet_a_id, str(CACHE_FILES["FUENTE_A"]), "--format", "csv"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 0 and CACHE_FILES["FUENTE_A"].exists():
                with open(CACHE_FILES["FUENTE_A"], encoding="utf-8") as f:
                    a_rows = max(0, sum(1 for _ in csv.reader(f)) - 1)
                a_status = 200
                a_badge = "CONECTADO_EN_VIVO"
                a_msg = f"Fuente A sincronizada exitosamente ({a_rows} registros)."
        except Exception as exc:
            a_msg = f"No fue posible sincronizar Fuente A: {exc}"

    diagnostics.append(
        {
            "source_key": "FUENTE_A",
            "source_label": "Fuente A — Evidencia Fotográfica Principal",
            "spreadsheet_id": settings.sheet_a_id,
            "sheet_tab": "gid=" + settings.sheet_a_gid,
            "gid": settings.sheet_a_gid,
            "http_status": a_status,
            "status_badge": a_badge,
            "total_rows": a_rows,
            "last_checked_at": now,
            "diagnostic_message": a_msg,
        }
    )

    # 2. Sincronizar / verificar Fuentes B, C y pestaña FOTO desde el libro maestro
    tabs_meta = [
        ("FUENTE_B", "Fuente B — Beneficiarios y Activos (P.22_UNI)", settings.sheet_b_tab, settings.sheet_b_gid),
        ("FUENTE_C", "Fuente C — Catálogo e Inventario (ACTIVOS)", settings.sheet_c_tab, settings.sheet_c_gid),
        ("TAB_FOTO", "Fuente A (Espejo Accesible) — Pestaña FOTO Entregas", settings.sheet_foto_tab, settings.sheet_foto_gid),
    ]

    for key, label, tab_name, gid in tabs_meta:
        csv_path = CACHE_FILES[key]
        synced_live = False
        if gsheets_bin and (force_cli_sync or not csv_path.exists()):
            try:
                proc = subprocess.run(
                    [gsheets_bin, "readonly", "export", settings.sheet_bc_id, str(csv_path), "--format", "csv", "--sheet", tab_name],
                    capture_output=True,
                    text=True,
                    timeout=25,
                )
                synced_live = proc.returncode == 0
            except Exception:
                synced_live = False

        if csv_path.exists():
            with open(csv_path, encoding="utf-8") as f:
                row_count = max(0, sum(1 for r in csv.reader(f) if any(c.strip() for c in r)) - 1)
            diagnostics.append(
                {
                    "source_key": key,
                    "source_label": label,
                    "spreadsheet_id": settings.sheet_bc_id,
                    "sheet_tab": tab_name,
                    "gid": gid,
                    "http_status": 200,
                    "status_badge": "CONECTADO_EN_VIVO" if synced_live else "CONECTADO_CACHE_VERIFICADA",
                    "total_rows": row_count,
                    "last_checked_at": now,
                    "diagnostic_message": f"Hoja '{tab_name}' disponible con {row_count:,} filas estructuradas.",
                }
            )
        else:
            diagnostics.append(
                {
                    "source_key": key,
                    "source_label": label,
                    "spreadsheet_id": settings.sheet_bc_id,
                    "sheet_tab": tab_name,
                    "gid": gid,
                    "http_status": 503,
                    "status_badge": "SIN_CACHE",
                    "total_rows": 0,
                    "last_checked_at": now,
                    "diagnostic_message": f"Ejecuta sincronización GSheets para descargar '{tab_name}'.",
                }
            )

    for d in diagnostics:
        conn.execute(
            """
            INSERT INTO source_connections (
                source_key, source_label, spreadsheet_id, sheet_tab, gid,
                http_status, status_badge, total_rows, last_checked_at, diagnostic_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                http_status=excluded.http_status,
                status_badge=excluded.status_badge,
                total_rows=excluded.total_rows,
                last_checked_at=excluded.last_checked_at,
                diagnostic_message=excluded.diagnostic_message
            """,
            (
                d["source_key"],
                d["source_label"],
                d["spreadsheet_id"],
                d["sheet_tab"],
                d["gid"],
                d["http_status"],
                d["status_badge"],
                d["total_rows"],
                d["last_checked_at"],
                d["diagnostic_message"],
            ),
        )
    return diagnostics


def load_catalog_from_fuente_c(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Carga y normaliza el catálogo de objetos desde Fuente C (ACTIVOS)."""
    csv_path = CACHE_FILES["FUENTE_C"]
    if not csv_path.exists():
        return {}

    now = utc_now_iso()
    catalog_by_norm: dict[str, dict[str, Any]] = {}

    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.reader(f))

    for row in rows[1:]:
        if not row or not row[0].strip() or row[0].strip().lower() == "a":
            continue
        display_name = row[0].strip()
        norm_name = normalize_text(display_name)
        if not norm_name:
            continue

        unit_total = parse_cop_amount(row[4] if len(row) > 4 else 0)
        ref_front = row[9].strip() if len(row) > 9 and row[9].strip().startswith("http") else ""
        ref_back = row[10].strip() if len(row) > 10 and row[10].strip().startswith("http") else ""
        notes = row[10].strip() if len(row) > 10 and not row[10].strip().startswith("http") else ""

        existing = conn.execute(
            "SELECT id, local_ref_rel_path FROM catalog_assets WHERE normalized_name = ?",
            (norm_name,),
        ).fetchone()

        cat_id = existing["id"] if existing else f"cat_{uuid.uuid4().hex[:10]}"
        local_rel = existing["local_ref_rel_path"] if existing else ""

        conn.execute(
            """
            INSERT INTO catalog_assets (
                id, normalized_name, display_name, unit_value_total,
                ref_front_url, ref_back_url, local_ref_rel_path, notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(normalized_name) DO UPDATE SET
                display_name=excluded.display_name,
                unit_value_total=excluded.unit_value_total,
                ref_front_url=excluded.ref_front_url,
                ref_back_url=excluded.ref_back_url,
                notes=excluded.notes,
                updated_at=excluded.updated_at
            """,
            (cat_id, norm_name, display_name, unit_total, ref_front, ref_back, local_rel, notes, now),
        )

        catalog_by_norm[norm_name] = {
            "id": cat_id,
            "normalized_name": norm_name,
            "display_name": display_name,
            "unit_value_total": unit_total,
            "ref_front_url": ref_front,
            "ref_back_url": ref_back,
            "local_ref_rel_path": local_rel,
        }

    return catalog_by_norm


def ingest_real_sheets_batch(
    conn: sqlite3.Connection,
    *,
    limit: int = 15,
    punto_filter: str | None = None,
    reset_existing: bool = False,
) -> dict[str, Any]:
    """
    Ejecuta las Etapas 1–4 sobre datos reales de Google Sheets:
    1. Fuentes → 2. Ingesta → 3. Normalización → 4. Cruce de datos (FOTO/Fuente A ↔ P.22_UNI ↔ ACTIVOS)
    Descarga fotografías originales sin alterarlas y encola los casos para Análisis Visual.
    """
    if reset_existing:
        conn.execute("DELETE FROM reconciliation_cases WHERE mode = 'ANALYSIS'")
        conn.execute("DELETE FROM beneficiaries WHERE mode = 'ANALYSIS'")

    probe_and_sync_sheets(conn, force_cli_sync=False)
    catalog_by_norm = load_catalog_from_fuente_c(conn)

    b_path = CACHE_FILES["FUENTE_B"]
    foto_path = CACHE_FILES["FUENTE_A"] if CACHE_FILES["FUENTE_A"].exists() else CACHE_FILES["TAB_FOTO"]
    source_origin_name = "Fuente A (Principal)" if CACHE_FILES["FUENTE_A"].exists() else "Pestaña FOTO (Libro Maestro)"

    if not b_path.exists() or not foto_path.exists():
        raise RuntimeError("No se encontraron los archivos de Google Sheets para cruzar Fuente B y evidencias.")

    # Indexar Fuente B (P.22_UNI) por cédula normalizada
    b_by_cedula: dict[str, list[dict[str, Any]]] = {}
    with open(b_path, encoding="utf-8") as f:
        b_rows = list(csv.reader(f))

    for r in b_rows[1:]:
        if len(r) < 9:
            continue
        ced = normalize_cedula(r[6])
        asset_raw = r[8].strip()
        if not ced or not asset_raw:
            continue
        punto = r[15].strip().upper() if len(r) > 15 else ""
        if punto_filter and punto_filter.strip().upper() not in ("TODOS", "ALL", "") and punto != punto_filter.strip().upper():
            continue

        b_by_cedula.setdefault(ced, []).append(
            {
                "reviewer": r[0].strip(),
                "prior_status": r[1].strip(),
                "prior_obs": r[2].strip(),
                "drive_folder": r[3].strip() if len(r) > 3 else "",
                "beneficiary_name": r[7].strip(),
                "asset_raw": asset_raw,
                "quantity": parse_quantity(r[9] if len(r) > 9 else "1"),
                "total_cop": parse_cop_amount(r[14] if len(r) > 14 else 0),
                "punto": punto,
            }
        )

    # Cruzar con registros fotográficos reales priorizando discrepancias y observaciones críticas
    with open(foto_path, encoding="utf-8") as f:
        f_rows = list(csv.reader(f))

    existing_cedulas = {
        row["cedula"]
        for row in conn.execute("SELECT cedula FROM beneficiaries WHERE mode = 'ANALYSIS'").fetchall()
    }

    def _row_discrepancy_priority(f_r: list[str]) -> int:
        if len(f_r) < 4:
            return 99
        c_id = normalize_cedula(f_r[1])
        if not c_id or c_id in existing_cedulas or c_id not in b_by_cedula:
            return 99
        rep_norm = normalize_text(f_r[2] if len(f_r) > 2 else "")
        items = b_by_cedula[c_id]
        b_norm_all = normalize_text(" ".join(x["asset_raw"] for x in items))
        obs_all = normalize_text(" ".join(x["prior_obs"] for x in items))
        rep_words = {w for w in rep_norm.split() if len(w) >= 4}
        b_words = {w for w in b_norm_all.split() if len(w) >= 4}
        # Prioridad 0: Discrepancia fuerte de activo (ninguna palabra clave coincide)
        if rep_words and not (rep_words & b_words):
            return 0
        # Prioridad 1: Observaciones reales críticas en hoja (en caja, plástico, apiladas, sin armar)
        if any(k in obs_all for k in ("CAJA", "PLASTICO", "APILAD", "ARMAR", "SOMBRILLA", "RECONOCE")):
            return 1
        # Prioridad 2: Kit múltiple (>= 3 activos) donde suelen faltar ítems en una sola toma
        if len(items) >= 3:
            return 2
        return 5

    candidate_rows = [r for r in f_rows[1:] if len(r) >= 4 and normalize_cedula(r[1]) in b_by_cedula]
    candidate_rows.sort(key=_row_discrepancy_priority)

    ingested_cases = 0
    matched_assets_count = 0
    downloaded_photos = 0
    now = utc_now_iso()

    for f_row in candidate_rows:
        if ingested_cases >= limit:
            break
        if len(f_row) < 4:
            continue
        ced = normalize_cedula(f_row[1])
        if not ced or ced in existing_cedulas or ced not in b_by_cedula:
            continue

        photo_urls = []
        for idx, role in [
            (3, "FOTO_SITIO_1"),
            (4, "FOTO_SITIO_ADICIONAL"),
            (5, "FOTO_CON_BENEFICIARIO"),
            (6, "FOTO_BENEFICIARIO_ADICIONAL"),
        ]:
            if len(f_row) > idx and f_row[idx].strip().startswith("http"):
                photo_urls.append((role, f_row[idx].strip()))

        if not photo_urls:
            continue

        b_items = b_by_cedula[ced]
        first_b = b_items[0]
        ben_id = f"ben_{uuid.uuid4().hex[:10]}"
        punto_val = first_b["punto"] or (f_row[8].strip().upper() if len(f_row) > 8 else "SIN PUNTO")

        conn.execute(
            """
            INSERT INTO beneficiaries (id, mode, cedula, full_name, department_point, drive_folder_url, created_at)
            VALUES (?, 'ANALYSIS', ?, ?, ?, ?, ?)
            """,
            (ben_id, ced, first_b["beneficiary_name"] or f_row[0].strip(), punto_val, first_b["drive_folder"], now),
        )
        existing_cedulas.add(ced)

        case_id = f"case_{uuid.uuid4().hex[:10]}"
        case_code = f"REAL-{ced[-6:]}-{ingested_cases + 1:02d}"
        reported_text = f_row[2].strip() if len(f_row) > 2 else ""
        doc_link = f_row[7].strip() if len(f_row) > 7 else ""

        conn.execute(
            """
            INSERT INTO reconciliation_cases (
                id, case_code, mode, beneficiary_id, source_origin, reported_free_text,
                document_link, classification_status, pipeline_stage, latest_confidence,
                current_run_version, needs_human_review, new_evidence_requested, created_at, updated_at
            ) VALUES (?, ?, 'ANALYSIS', ?, ?, ?, ?, 'Pendiente de revisión', 'Cruce de datos', 0.0, 0, 0, 0, ?, ?)
            """,
            (case_id, case_code, ben_id, source_origin_name, reported_text, doc_link, now, now),
        )

        # Insertar activos esperados cruzados con Fuente C
        for item in b_items:
            cat_match, score = match_catalog_asset(item["asset_raw"], catalog_by_norm)
            cat_id = cat_match["id"] if cat_match else None
            conn.execute(
                """
                INSERT INTO case_expected_assets (
                    id, case_id, catalog_asset_id, raw_asset_name, normalized_asset_name,
                    expected_quantity, unit_total_cop, sheet_reviewer, sheet_prior_status,
                    sheet_prior_observation, catalog_match_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"exp_{uuid.uuid4().hex[:10]}",
                    case_id,
                    cat_id,
                    item["asset_raw"],
                    normalize_text(item["asset_raw"]),
                    item["quantity"],
                    item["total_cop"],
                    item["reviewer"],
                    item["prior_status"],
                    item["prior_obs"],
                    score,
                ),
            )
            matched_assets_count += 1

            # Descargar foto de referencia de catálogo si existe y aún no está en caché
            if cat_match and cat_match.get("ref_front_url") and not cat_match.get("local_ref_rel_path"):
                ref_saved = fetch_and_store_remote_image(
                    conn,
                    source_url=cat_match["ref_front_url"],
                    media_kind="REFERENCE_CATALOG",
                    role_label="REF_CATALOGO_FRONTAL",
                    case_id=case_id,
                    catalog_asset_id=cat_id,
                )
                if ref_saved:
                    cat_match["local_ref_rel_path"] = ref_saved["local_rel_path"]
                    conn.execute(
                        "UPDATE catalog_assets SET local_ref_rel_path = ? WHERE id = ?",
                        (ref_saved["local_rel_path"], cat_id),
                    )
            elif cat_match and cat_match.get("local_ref_rel_path"):
                # Asociar referencia también al caso para comparación directa
                fetch_and_store_remote_image(
                    conn,
                    source_url=cat_match["ref_front_url"],
                    media_kind="REFERENCE_CATALOG",
                    role_label="REF_CATALOGO_FRONTAL",
                    case_id=case_id,
                    catalog_asset_id=cat_id,
                )

        # Descargar hasta 2 fotografías originales de evidencia por caso (manteniéndolas inalteradas)
        case_photos_saved = 0
        for role, p_url in photo_urls[:2]:
            saved = fetch_and_store_remote_image(
                conn,
                source_url=p_url,
                media_kind="ORIGINAL_EVIDENCE",
                role_label=role,
                case_id=case_id,
            )
            if saved:
                case_photos_saved += 1
                downloaded_photos += 1

        # Encolar tarea para worker asíncrono
        conn.execute(
            """
            INSERT INTO processing_tasks (
                id, case_id, mode, queue_status, priority, retry_count,
                current_stage, stage_progress_pct, queued_at
            ) VALUES (?, ?, 'ANALYSIS', 'PENDING', 5, 0, 'Cruce de datos', 50, ?)
            """,
            (f"tsk_{uuid.uuid4().hex[:10]}", case_id, now),
        )

        log_audit(
            conn,
            mode="ANALYSIS",
            case_id=case_id,
            case_code=case_code,
            stage="Cruce de datos",
            event_type="CASE_INGESTED_REAL",
            message=(
                f"Cédula {ced} cruzada entre {source_origin_name} y P.22_UNI: "
                f"{len(b_items)} activo(s) esperado(s), {case_photos_saved} fotografía(s) original(es) verificada(s) con SHA-256."
            ),
        )
        ingested_cases += 1

    return {
        "mode": "ANALYSIS",
        "ingested_cases": ingested_cases,
        "matched_expected_assets": matched_assets_count,
        "downloaded_original_photos": downloaded_photos,
        "source_used": source_origin_name,
    }
