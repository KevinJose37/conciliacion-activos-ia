import os
from pathlib import Path
from dotenv import load_dotenv, set_key

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
load_dotenv(ENV_PATH, override=True)

STORAGE_DIR = BASE_DIR / "storage"
ORIGINALS_DIR = STORAGE_DIR / "originals"
REFERENCES_DIR = STORAGE_DIR / "references"
ILLUSTRATIVE_DIR = STORAGE_DIR / "illustrative"
EXPORTS_CACHE_DIR = STORAGE_DIR / "exports_cache"
DB_PATH = STORAGE_DIR / "reconciliation.db"
FRONTEND_DIR = BASE_DIR / "frontend"

for _d in (STORAGE_DIR, ORIGINALS_DIR, REFERENCES_DIR, ILLUSTRATIVE_DIR, EXPORTS_CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)


class Settings:
    """Configuración centralizada leída desde variables de entorno."""

    @property
    def gemini_api_key(self) -> str:
        return (os.getenv("GEMINI_API_KEY") or "").strip()

    @property
    def has_gemini_key(self) -> bool:
        return len(self.gemini_api_key) >= 12

    @property
    def ai_vision_model(self) -> str:
        return (os.getenv("AI_VISION_MODEL") or "gemini-2.5-flash").strip()

    @property
    def ai_image_model(self) -> str:
        return (os.getenv("AI_IMAGE_MODEL") or "imagen-3.0-generate-002").strip()

    @property
    def sheet_a_id(self) -> str:
        return os.getenv("SHEET_A_ID", "1yDb2F7PW1yJQTBBw26Zhxxhp93ADkHM8IE3N6LRhxdo").strip()

    @property
    def sheet_a_gid(self) -> str:
        return os.getenv("SHEET_A_GID", "1457588506").strip()

    @property
    def sheet_bc_id(self) -> str:
        return os.getenv("SHEET_BC_ID", "1X1DYM_ZEZjiL1wy1fYGEpIO0MgaswTd00ocK-NoVfH8").strip()

    @property
    def sheet_b_tab(self) -> str:
        return os.getenv("SHEET_B_TAB", "P.22_UNI").strip()

    @property
    def sheet_b_gid(self) -> str:
        return os.getenv("SHEET_B_GID", "1647181579").strip()

    @property
    def sheet_c_tab(self) -> str:
        return os.getenv("SHEET_C_TAB", "ACTIVOS").strip()

    @property
    def sheet_c_gid(self) -> str:
        return os.getenv("SHEET_C_GID", "1117516639").strip()

    @property
    def sheet_foto_tab(self) -> str:
        return os.getenv("SHEET_FOTO_TAB", "FOTO").strip()

    @property
    def sheet_foto_gid(self) -> str:
        return os.getenv("SHEET_FOTO_GID", "2072268987").strip()

    @property
    def app_host(self) -> str:
        return os.getenv("APP_HOST", "127.0.0.1").strip()

    @property
    def app_port(self) -> int:
        return int(os.getenv("APP_PORT", "8088"))

    @property
    def worker_step_delay_ms(self) -> int:
        return int(os.getenv("WORKER_STEP_DELAY_MS", "450"))

    def update_ai_credentials(self, api_key: str | None = None, vision_model: str | None = None, image_model: str | None = None) -> None:
        """Actualiza credenciales en servidor (.env + entorno) sin exponer nunca el valor al cliente."""
        if not ENV_PATH.exists():
            ENV_PATH.write_text("", encoding="utf-8")
        if api_key is not None:
            clean_key = api_key.strip()
            os.environ["GEMINI_API_KEY"] = clean_key
            set_key(str(ENV_PATH), "GEMINI_API_KEY", clean_key)
        if vision_model:
            os.environ["AI_VISION_MODEL"] = vision_model.strip()
            set_key(str(ENV_PATH), "AI_VISION_MODEL", vision_model.strip())
        if image_model:
            os.environ["AI_IMAGE_MODEL"] = image_model.strip()
            set_key(str(ENV_PATH), "AI_IMAGE_MODEL", image_model.strip())

    def public_ai_status(self) -> dict:
        """Retorna únicamente metadatos seguros (jamás incluye la clave)."""
        key = self.gemini_api_key
        masked = f"••••••{key[-4:]}" if len(key) >= 8 else ("Configurada" if key else "No configurada (Usando Mock Determinista)")
        return {
            "ai_key_configured": self.has_gemini_key,
            "key_status_label": masked,
            "active_provider": "GEMINI_API_LIVE" if self.has_gemini_key else "MOCK_ENGINE_IDENTIFIED",
            "vision_model": self.ai_vision_model,
            "image_model": self.ai_image_model,
            "env_file_path": ".env (GEMINI_API_KEY)",
        }


settings = Settings()
