# VerifIA DataOps — Pipeline Inteligente de Conciliación de Activos y Verificación Fotográfica

Plataforma web modular para conciliar entregas de activos en terreno cruzando registros de **Google Sheets** (Fuentes A, B y C) con **evidencia fotográfica documental** mediante visión artificial configurable y revisión humana trazable (*human-in-the-loop*).

## Ejecución Rápida

```powershell
cd C:\Users\kevin\.gemini\antigravity\scratch\conciliacion-activos-ia
python -m pip install -r requirements.txt
python run.py
```

Abre en el navegador: **http://127.0.0.1:8088**

## Configurar Clave de IA (`GEMINI_API_KEY`)

Tienes dos formas seguras (la clave jamás se expone en el frontend):
1. En el archivo [`.env`](./.env):
   ```env
   GEMINI_API_KEY=tu_clave_aqui
   AI_VISION_MODEL=gemini-2.5-flash
   AI_IMAGE_MODEL=imagen-3.0-generate-002
   ```
2. Desde el botón superior **"IA: Mock Identificado / Configurar"** dentro del dashboard, que almacena la clave directamente en `.env` del servidor.

Mientras `GEMINI_API_KEY` esté vacía, el sistema utiliza `MOCK_ENGINE_IDENTIFIED` (claramente etiquetado en base de datos y UI).
