from fastapi import APIRouter

from backend.config import settings
from backend.database import db_session, log_audit
from backend.models import AISettingsUpdateRequest

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


@router.get("/ai")
def get_ai_settings():
    """Retorna metadatos seguros de la integración de IA (jamás retorna la API key)."""
    return settings.public_ai_status()


@router.post("/ai")
def update_ai_settings(req: AISettingsUpdateRequest):
    """Guarda la clave GEMINI_API_KEY en el servidor (.env) sin exponerla en respuestas HTTP."""
    if req.clear_key:
        settings.update_ai_credentials(api_key="", vision_model=req.vision_model, image_model=req.image_model)
        msg = "Clave de API eliminada; se activó el Motor Mock Determinista identificado."
    else:
        settings.update_ai_credentials(
            api_key=req.gemini_api_key if req.gemini_api_key is not None else None,
            vision_model=req.vision_model,
            image_model=req.image_model,
        )
        msg = "Configuración del servicio de IA actualizada en servidor (.env)."

    with db_session() as conn:
        log_audit(
            conn,
            stage="Fuentes",
            event_type="AI_CONFIG_UPDATED",
            actor="Administrador",
            message=msg,
        )

    return {"ok": True, "message": msg, "ai_service": settings.public_ai_status()}
