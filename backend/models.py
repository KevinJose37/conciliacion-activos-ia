from typing import Literal, Optional
from pydantic import BaseModel, Field

ClassificationStatus = Literal[
    "Verificado",
    "Coincidencia parcial",
    "No verificable",
    "Posible discrepancia",
    "Pendiente de revisión",
    "Requiere nueva evidencia",
    "Revisado",
]

QueueStatus = Literal[
    "PENDING",
    "PROCESSING",
    "PROCESSED",
    "FAILED",
    "IN_REVIEW",
    "RETRIED",
]

PipelineStageName = Literal[
    "Fuentes",
    "Ingesta",
    "Normalización",
    "Cruce de datos",
    "Análisis visual",
    "Validación",
    "Revisión",
    "Resultado",
]

PIPELINE_STAGES_ORDER: list[str] = [
    "Fuentes",
    "Ingesta",
    "Normalización",
    "Cruce de datos",
    "Análisis visual",
    "Validación",
    "Revisión",
    "Resultado",
]


class IngestRequest(BaseModel):
    mode: Literal["DEMO", "ANALYSIS"] = "DEMO"
    limit: int = Field(default=18, ge=1, le=200)
    punto_filter: Optional[str] = None
    reset_mode_data: bool = False
    auto_start_worker: bool = True


class FeedbackCreateRequest(BaseModel):
    author_name: str = Field(default="Revisor Operativo", min_length=2, max_length=80)
    feedback_category: Literal[
        "CALIDAD_INSUFICIENTE",
        "OCLUSION_PARCIAL",
        "ASOCIACION_INCORRECTA",
        "ANGULO_INADECUADO",
        "ERROR_DETECCION_IA",
        "DECISION_CIERRE",
        "OTRO",
    ] = "OTRO"
    comment_text: str = Field(..., min_length=3, max_length=1500)
    decision_status_override: Optional[ClassificationStatus] = None
    request_new_evidence: bool = False
    trigger_retry_analysis: bool = False


class RetryCaseRequest(BaseModel):
    reason: Optional[str] = "Reintento manual solicitado desde consola"
    author_name: str = "Operador Pipeline"


class RequestEvidencePayload(BaseModel):
    author_name: str = "Revisor Operativo"
    instructions: str = Field(
        default="Solicitar nueva fotografía nítida mostrando el activo completo fuera del embalaje y junto al beneficiario.",
        min_length=5,
        max_length=1000,
    )


class AISettingsUpdateRequest(BaseModel):
    gemini_api_key: Optional[str] = None
    vision_model: Optional[str] = None
    image_model: Optional[str] = None
    clear_key: bool = False


class GenerateIllustrativeRequest(BaseModel):
    generation_goal: Literal["ESCENA_ESPERADA", "COMPARATIVA_DISCREPANCIA", "GUIA_TOMA_CAMPO"] = "ESCENA_ESPERADA"
    custom_prompt: Optional[str] = None
    author_name: str = "Operador Visual"


class BBoxItemPayload(BaseModel):
    label: str
    matched_expected_asset: Optional[str] = None
    visibility: Literal["VISIBLE", "PARTIAL", "UNVERIFIABLE"] = "VISIBLE"
    observed_count: int = 1
    confidence: float = 1.0
    bbox: list[int] = Field(..., min_length=4, max_length=4)
    note: str = "Anotación corregida manualmente por revisor"


class BBoxCorrectionRequest(BaseModel):
    author_name: str = "Auditor Visual"
    detections: list[BBoxItemPayload]
    resolution_notes: str = "Corrección manual de cajas delimitadoras (bounding boxes) sobre fotografía"
    new_status: Optional[ClassificationStatus] = None


class AssetAdjustmentItem(BaseModel):
    expected_asset_id: str
    raw_asset_name: str
    expected_quantity: int = Field(ge=1, le=999)
    sheet_prior_observation: str = ""


class ReconcileCorrectionRequest(BaseModel):
    author_name: str = "Auditor de Conciliación"
    correction_action: Literal[
        "HOMOLOGAR_SINONIMO",
        "AJUSTAR_ACTIVOS_CONCILIADOS",
        "CORREGIR_ASOCIACION_CEDULA",
        "ORDEN_SUBSANACION_CAMPO",
    ]
    updated_reported_text: Optional[str] = None
    adjusted_assets: Optional[list[AssetAdjustmentItem]] = None
    resolution_notes: str = Field(..., min_length=4, max_length=1500)
    target_status: ClassificationStatus = "Revisado"
    auto_generate_visual_guide: bool = False

