import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from backend.config import DB_PATH

_db_lock = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    with _db_lock:
        conn = get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS source_connections (
    source_key TEXT PRIMARY KEY,
    source_label TEXT NOT NULL,
    spreadsheet_id TEXT NOT NULL,
    sheet_tab TEXT NOT NULL,
    gid TEXT NOT NULL,
    http_status INTEGER NOT NULL,
    status_badge TEXT NOT NULL,
    total_rows INTEGER DEFAULT 0,
    last_checked_at TEXT NOT NULL,
    diagnostic_message TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS beneficiaries (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    cedula TEXT NOT NULL,
    full_name TEXT NOT NULL,
    department_point TEXT DEFAULT '',
    drive_folder_url TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(mode, cedula)
);

CREATE TABLE IF NOT EXISTS catalog_assets (
    id TEXT PRIMARY KEY,
    normalized_name TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    unit_value_total REAL DEFAULT 0,
    ref_front_url TEXT DEFAULT '',
    ref_back_url TEXT DEFAULT '',
    local_ref_rel_path TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconciliation_cases (
    id TEXT PRIMARY KEY,
    case_code TEXT NOT NULL UNIQUE,
    mode TEXT NOT NULL, -- DEMO | ANALYSIS
    beneficiary_id TEXT NOT NULL REFERENCES beneficiaries(id) ON DELETE CASCADE,
    source_origin TEXT NOT NULL,
    reported_free_text TEXT DEFAULT '',
    document_link TEXT DEFAULT '',
    classification_status TEXT NOT NULL DEFAULT 'Pendiente de revisión',
    pipeline_stage TEXT NOT NULL DEFAULT 'Ingesta',
    latest_confidence REAL DEFAULT 0.0,
    current_run_version INTEGER DEFAULT 0,
    needs_human_review INTEGER DEFAULT 0,
    new_evidence_requested INTEGER DEFAULT 0,
    evidence_request_note TEXT DEFAULT '',
    simulate_transient_failure INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_expected_assets (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES reconciliation_cases(id) ON DELETE CASCADE,
    catalog_asset_id TEXT REFERENCES catalog_assets(id),
    raw_asset_name TEXT NOT NULL,
    normalized_asset_name TEXT NOT NULL,
    expected_quantity INTEGER NOT NULL DEFAULT 1,
    unit_total_cop REAL DEFAULT 0,
    sheet_reviewer TEXT DEFAULT '',
    sheet_prior_status TEXT DEFAULT '',
    sheet_prior_observation TEXT DEFAULT '',
    catalog_match_score REAL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS media_files (
    id TEXT PRIMARY KEY,
    case_id TEXT REFERENCES reconciliation_cases(id) ON DELETE CASCADE,
    catalog_asset_id TEXT REFERENCES catalog_assets(id) ON DELETE SET NULL,
    media_kind TEXT NOT NULL, -- ORIGINAL_EVIDENCE | REFERENCE_CATALOG | AI_ILLUSTRATIVE
    is_ai_generated INTEGER NOT NULL DEFAULT 0,
    permanent_disclaimer TEXT DEFAULT '',
    role_label TEXT NOT NULL,
    source_url TEXT DEFAULT '',
    local_rel_path TEXT NOT NULL,
    sha256_hash TEXT NOT NULL,
    width INTEGER DEFAULT 0,
    height INTEGER DEFAULT 0,
    file_size_bytes INTEGER DEFAULT 0,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processing_tasks (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL UNIQUE REFERENCES reconciliation_cases(id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    queue_status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING | PROCESSING | PROCESSED | FAILED | IN_REVIEW | RETRIED
    priority INTEGER DEFAULT 5,
    retry_count INTEGER DEFAULT 0,
    current_stage TEXT NOT NULL DEFAULT 'Ingesta',
    stage_progress_pct INTEGER DEFAULT 15,
    last_error TEXT DEFAULT '',
    queued_at TEXT NOT NULL,
    started_at TEXT DEFAULT '',
    finished_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES reconciliation_cases(id) ON DELETE CASCADE,
    run_version INTEGER NOT NULL,
    provider_type TEXT NOT NULL, -- GEMINI_API_LIVE | MOCK_ENGINE_IDENTIFIED
    model_name TEXT NOT NULL,
    prompt_feedback_context TEXT DEFAULT '',
    resulting_status TEXT NOT NULL,
    confidence_score REAL NOT NULL,
    visual_factors_json TEXT NOT NULL,
    detections_json TEXT NOT NULL,
    unverified_elements_json TEXT NOT NULL,
    discrepancy_explanation TEXT NOT NULL,
    recommended_action TEXT NOT NULL,
    duration_ms INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(case_id, run_version)
);

CREATE TABLE IF NOT EXISTS reviewer_feedback (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES reconciliation_cases(id) ON DELETE CASCADE,
    linked_run_version INTEGER NOT NULL DEFAULT 0,
    author_name TEXT NOT NULL,
    feedback_category TEXT NOT NULL,
    comment_text TEXT NOT NULL,
    decision_status_override TEXT DEFAULT '',
    requested_new_evidence INTEGER DEFAULT 0,
    triggered_reanalysis INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_corrections (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES reconciliation_cases(id) ON DELETE CASCADE,
    correction_type TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    before_snapshot_json TEXT NOT NULL,
    after_snapshot_json TEXT NOT NULL,
    resolution_notes TEXT NOT NULL,
    resulting_status TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL DEFAULT 'SYSTEM',
    case_id TEXT DEFAULT '',
    case_code TEXT DEFAULT '',
    stage TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'INFO',
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'PIPELINE',
    message TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cases_mode_status ON reconciliation_cases(mode, classification_status);
CREATE INDEX IF NOT EXISTS idx_tasks_mode_status ON processing_tasks(mode, queue_status);
CREATE INDEX IF NOT EXISTS idx_runs_case ON analysis_runs(case_id, run_version DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_case ON reviewer_feedback(case_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at DESC);
"""


def init_db() -> None:
    with db_session() as conn:
        conn.executescript(SCHEMA_SQL)


def log_audit(
    conn: sqlite3.Connection,
    *,
    stage: str,
    event_type: str,
    message: str,
    mode: str = "SYSTEM",
    case_id: str = "",
    case_code: str = "",
    level: str = "INFO",
    actor: str = "PIPELINE",
    details: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (mode, case_id, case_code, stage, level, event_type, actor, message, details_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            mode,
            case_id,
            case_code,
            stage,
            level,
            event_type,
            actor,
            message,
            json.dumps(details or {}, ensure_ascii=False),
            utc_now_iso(),
        ),
    )
