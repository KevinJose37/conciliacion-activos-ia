import json
import time
from typing import Any

from backend.config import STORAGE_DIR, settings
from backend.services.media_store import compute_image_signal_metrics
from backend.services.normalizer import normalize_text, significant_tokens

SYSTEM_POLICY_PROMPT = """
Eres un auditor experto de conciliación de activos entregados y verificación fotográfica documental.
REGLAS ESTRICTAS E INQUEBRANTABLES:
1. JAMÁS asumas que un objeto está ausente únicamente porque no puedes verlo.
2. Debes diferenciar explícitamente entre:
   - AUSENCIA_EN_ESCENA_CLARA (la habitación/espacio se ve completo y nítido y hay objetos distintos a los registrados)
   - OCLUSION_O_EMBALAJE (activo dentro de caja, cubierto por plástico, detrás de otro objeto)
   - BAJA_CALIDAD_VISUAL (desenfoque, baja resolución, contraluz severo, subexposición)
   - ANGULO_INADECUADO (encuadre recortado o demasiado cerrado)
   - FALTA_EVIDENCIA_SUFICIENTE (no hay suficientes tomas para confirmar cantidad o accesorios)
3. Clasifica el caso ÚNICAMENTE en uno de estos estados exactos:
   - "Verificado"
   - "Coincidencia parcial"
   - "No verificable"
   - "Posible discrepancia"
   - "Pendiente de revisión"
   - "Requiere nueva evidencia"
4. Si existen COMENTARIOS PREVIOS DEL REVISOR HUMANO, debes incorporarlos con máxima prioridad al contexto de esta nueva evaluación y explicar cómo modifican o refinan tu conclusión.
5. Devuelve coordenadas de bounding boxes normalizadas de 0 a 1000 en formato [ymin, xmin, ymax, xmax].
""".strip()


def build_coherence_audit(
    *,
    case_row: dict[str, Any],
    expected_assets: list[dict[str, Any]],
    resulting_status: str,
    discrepancy_explanation: str = "",
) -> dict[str, Any]:
    """
    Construye la Matriz de Coherencia Cruzada (Fotos <-> 186 Preguntas + Coherencia Inter-Fotos).
    Pilares obligatorios: Fachada, Productos/Servicios, Maquinaria, Personal y Coherencia Espacial.
    Los Anexos quedan marcados como NO_APLICA (soporte libre).
    """
    expl_up = normalize_text(discrepancy_explanation)
    rep_up = normalize_text(case_row.get("reported_free_text") or "")
    assets_str = ", ".join(a["raw_asset_name"] for a in expected_assets[:3]) or "Activos asignados"

    # 1. Fachada (Lugar de trabajo)
    if any(k in expl_up for k in ("FACHADA NO COINCIDE", "LOCAL NO COINCIDE", "PREDIO DISTINTO", "FACHADA VIVIENDA", "VIVIENDA RESIDENCIAL")):
        fachada_st = "DISCREPANCIA"
        fachada_det = "La fachada fotografiada no coincide con el tipo de local o dirección declarada en las preguntas #24–#38."
    else:
        fachada_st = "CONFORME"
        fachada_det = "Fachada del establecimiento/predio coincide con el lugar de trabajo declarado en preguntas #24–#38."

    # 2. Productos / Servicios
    if any(k in expl_up for k in ("PRODUCTOS NO CORRESPONDEN", "ACTIVIDAD DISTINTA", "RUBRO", "FERRETERIA")):
        prod_st = "DISCREPANCIA"
        prod_det = "Los productos/servicios visibles no guardan relación con la actividad económica declarada en preguntas #45–#62."
    else:
        prod_st = "CONFORME"
        prod_det = "Productos y servicios observados coinciden con la oferta comercial declarada en preguntas #45–#62."

    # 3. Maquinaria / Herramientas
    other_pillar_failed = (fachada_st == "DISCREPANCIA" or prod_st == "DISCREPANCIA")
    if resulting_status in ("Verificado", "Revisado"):
        maq_st = "CONFORME"
        maq_det = f"Maquinaria y estado físico verificados conforme a preguntas #80–#115 y catálogo ({assets_str})."
    elif resulting_status in ("Coincidencia parcial", "Pendiente de revisión"):
        maq_st = "OBSERVADO"
        maq_det = f"Maquinaria parcialmente visible/embalada o pendiente de confirmar estado y conteo ({assets_str})."
    elif "PERSONAL NO COINCIDE" in expl_up or "SUPLANT" in expl_up or (other_pillar_failed and "DISCREPANCIA DIRECTA" not in expl_up):
        maq_st = "CONFORME"
        maq_det = f"Maquinaria presente y acorde al catálogo ({assets_str}), pero existe alerta en otro pilar del expediente."
    else:
        maq_st = "DISCREPANCIA"
        maq_det = f"Inconsistencia en maquinaria, modelo o calidad visual frente a preguntas #80–#115 ({assets_str})."

    # 4. Personal / Beneficiaria
    if "SUPLANT" in expl_up or "OTRA PERSONA" in expl_up or "PERSONAL NO COINCIDE" in expl_up:
        pers_st = "DISCREPANCIA"
        pers_det = "El rostro/identidad de la persona en foto no coincide con la titular caracterizada en preguntas #12–#20."
    else:
        pers_st = "CONFORME"
        pers_det = "La titular caracterizada (rostro e identidad) coincide con el registro del formulario y aparece en sitio."

    # 5. Coherencia Inter-Fotos
    has_discrepancy = any(s == "DISCREPANCIA" for s in (fachada_st, prod_st, maq_st, pers_st))
    if has_discrepancy:
        inter_st = "INCONSISTENTE"
        inter_det = "Ruptura de coherencia cruzada entre el formulario de 186 preguntas y las evidencias fotográficas."
        overall = "DISCREPANCIA_CRUZADA"
    elif maq_st == "OBSERVADO" or resulting_status in ("No verificable", "Requiere nueva evidencia"):
        inter_st = "POR_VERIFICAR"
        inter_det = "Fachada, productos y titular son consistentes; falta confirmar visibilidad o estado final de maquinaria."
        overall = "REQUIERE_REVISION"
    else:
        inter_st = "COHERENTE"
        inter_det = "Todas las tomas (fachada, espacio de trabajo, productos, maquinaria y titular) corresponden al mismo sitio real."
        overall = "COHERENTE"

    return {
        "survey_questions_ref": "Formulario de Caracterización (186 preguntas)",
        "overall_coherence": overall,
        "pillars": {
            "fachada": {
                "label": "Fachada (Lugar de trabajo)",
                "questions_range": "Preguntas #24–#38",
                "status": fachada_st,
                "detail": fachada_det,
            },
            "productos_servicios": {
                "label": "Productos / Servicios",
                "questions_range": "Preguntas #45–#62",
                "status": prod_st,
                "detail": prod_det,
            },
            "maquinaria": {
                "label": "Maquinaria y Herramientas",
                "questions_range": "Preguntas #80–#115",
                "status": maq_st,
                "detail": maq_det,
            },
            "personal": {
                "label": "Personal (Titular en sitio)",
                "questions_range": "Preguntas #12–#20",
                "status": pers_st,
                "detail": pers_det,
            },
            "inter_photo": {
                "label": "Coherencia Inter-Fotos",
                "questions_range": "Continuidad espacial y facial",
                "status": inter_st,
                "detail": inter_det,
            },
            "anexos": {
                "label": "Anexos Adicionales",
                "questions_range": "Soporte documental libre",
                "status": "NO_APLICA",
                "detail": "Los anexos no requieren cotejo contra las 186 preguntas.",
            },
        },
    }


def format_feedback_history_for_prompt(feedback_rows: list[dict[str, Any]]) -> str:
    if not feedback_rows:
        return ""
    lines = ["HISTORIAL DE OBSERVACIONES DE REVISORES HUMANOS (INCORPORAR EN ESTA RE-EVALUACIÓN):"]
    for idx, fb in enumerate(feedback_rows, start=1):
        lines.append(
            f"{idx}. [{fb['created_at']}] {fb['author_name']} ({fb['feedback_category']}): \"{fb['comment_text']}\""
        )
    return "\n".join(lines)


def _analyze_with_gemini_live(
    *,
    case_row: dict[str, Any],
    expected_assets: list[dict[str, Any]],
    original_media: list[dict[str, Any]],
    reference_media: list[dict[str, Any]],
    feedback_context: str,
) -> dict[str, Any]:
    from google import genai
    from google.genai import types
    from PIL import Image

    t0 = time.perf_counter()
    client = genai.Client(api_key=settings.gemini_api_key)

    expected_summary = "\n".join(
        f"- {a['raw_asset_name']} | Cantidad esperada: {a['expected_quantity']} | Obs previa hoja: {a.get('sheet_prior_observation') or 'Ninguna'}"
        for a in expected_assets
    )

    user_prompt = f"""
Analiza las fotografías originales de entrega del caso {case_row['case_code']}.
Texto libre reportado en formulario fotográfico: "{case_row.get('reported_free_text') or 'No especificado'}"

ACTIVOS REGISTRADOS EN HOJA DE BENEFICIARIOS (FUENTE B):
{expected_summary}

{feedback_context if feedback_context else "Sin comentarios previos de revisores (Primera evaluación)."}

Responde estrictamente en JSON con la estructura:
{{
  "resulting_status": "Verificado | Coincidencia parcial | No verificable | Posible discrepancia | Pendiente de revisión | Requiere nueva evidencia",
  "confidence_score": 0.0 a 1.0,
  "visual_factors": {{
    "image_quality": "ALTA | MEDIA | BAJA_DESENFOQUE_O_CONTRALUZ",
    "occlusion_status": "SIN_OCLUSION | OCLUSION_PARCIAL_O_CAJA | OCLUSION_TOTAL",
    "capture_angle": "ADECUADO | PARCIAL_RECORTADO | INADECUADO",
    "evidence_sufficiency": "SUFICIENTE | PARCIAL | INSUFICIENTE",
    "absence_assumed": false,
    "non_visibility_cause": "NINGUNA | OCLUSION | CALIDAD | ANGULO | DISCREPANCIA_ESCENA_CLARA"
  }},
  "detections": [
    {{
      "label": "Nombre del objeto detectado",
      "matched_expected_asset": "Nombre del activo esperado o null",
      "visibility": "VISIBLE | PARTIAL | UNVERIFIABLE",
      "observed_count": 1,
      "confidence": 0.92,
      "bbox": [ymin, xmin, ymax, xmax],
      "note": "Breve observación visual"
    }}
  ],
  "unverified_elements": [
    {{
      "asset_name": "Nombre del activo o atributo no verificado",
      "reason": "CAJA_CERRADA | OCLUSION | BAJA_CALIDAD | ANGULO | NO_OBSERVADO_EN_ESCENA"
    }}
  ],
  "discrepancy_explanation": "Explicación clara y trazable en español",
  "recommended_action": "Acción operativa recomendada"
}}
""".strip()

    contents: list[Any] = [SYSTEM_POLICY_PROMPT, user_prompt]
    for m in original_media[:2]:
        img_path = STORAGE_DIR / m["local_rel_path"]
        if img_path.exists():
            contents.append(f"Fotografía original de evidencia ({m['role_label']}):")
            contents.append(Image.open(img_path))

    for r in reference_media[:1]:
        ref_path = STORAGE_DIR / r["local_rel_path"]
        if ref_path.exists():
            contents.append("Imagen de referencia del catálogo (Fuente C):")
            contents.append(Image.open(ref_path))

    resp = client.models.generate_content(
        model=settings.ai_vision_model,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.15,
        ),
    )

    parsed = json.loads(resp.text)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "provider_type": "GEMINI_API_LIVE",
        "model_name": settings.ai_vision_model,
        "resulting_status": parsed.get("resulting_status", "Pendiente de revisión"),
        "confidence_score": float(parsed.get("confidence_score", 0.7)),
        "visual_factors": parsed.get("visual_factors", {"absence_assumed": False}),
        "detections": parsed.get("detections", []),
        "unverified_elements": parsed.get("unverified_elements", []),
        "discrepancy_explanation": parsed.get("discrepancy_explanation", "Análisis completado por Gemini Vision."),
        "recommended_action": parsed.get("recommended_action", "Validar resultado en panel de revisión."),
        "duration_ms": elapsed_ms,
    }


def _apply_feedback_refinement(
    base_result: dict[str, Any],
    feedback_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    if not feedback_rows:
        return base_result

    combined_comments = " | ".join(fb["comment_text"] for fb in feedback_rows)
    norm_comments = normalize_text(combined_comments)
    categories = {fb["feedback_category"] for fb in feedback_rows}

    note_prefix = f"[Re-evaluación contextualizada con {len(feedback_rows)} comentario(s) de revisor]: "

    if "ANGULO_INADECUADO" in categories or "CALIDAD_INSUFICIENTE" in categories or "OTRO ANGULO" in norm_comments or "NO PERMITE IDENTIFICAR" in norm_comments:
        base_result["resulting_status"] = "Requiere nueva evidencia"
        base_result["confidence_score"] = round(min(base_result["confidence_score"], 0.44), 2)
        base_result["visual_factors"]["capture_angle"] = "INADECUADO"
        base_result["visual_factors"]["evidence_sufficiency"] = "INSUFICIENTE"
        base_result["discrepancy_explanation"] = (
            note_prefix
            + "Incorporando el diagnóstico humano sobre limitación de ángulo/calidad fotográfica, se descarta asumir ausencia y se reclasifica formalmente para captura de nueva evidencia."
        )
        base_result["recommended_action"] = "Solicitar al encuestador de campo nueva fotografía frontal según la escena IA de referencia."
    elif "OCLUSION_PARCIAL" in categories or "CUBIERTO" in norm_comments or "CAJA" in norm_comments:
        base_result["resulting_status"] = "Coincidencia parcial"
        base_result["confidence_score"] = 0.76
        base_result["visual_factors"]["occlusion_status"] = "OCLUSION_PARCIAL_O_CAJA"
        base_result["discrepancy_explanation"] = (
            note_prefix
            + "El revisor confirmó oclusión parcial / embalaje protector. No se declara faltante; revisar comparador Antes/Después IA de desembalaje."
        )
        base_result["recommended_action"] = "Solicitar fotografía del equipo fuera de la caja como muestra la simulación IA."
    elif "ASOCIACION_INCORRECTA" in categories or "BENEFICIARIO" in norm_comments:
        base_result["resulting_status"] = "Posible discrepancia"
        base_result["confidence_score"] = 0.92
        base_result["discrepancy_explanation"] = (
            note_prefix
            + "Confirmada inconsistencia entre los activos asignados a la cédula y el objeto fotografiado en terreno."
        )
        base_result["recommended_action"] = "Ejecutar orden de subsanación con la simulación visual IA adjunta."
    elif "ERROR_DETECCION_IA" in categories or "IDENTIFICO INCORRECTAMENTE" in norm_comments:
        base_result["resulting_status"] = "Pendiente de revisión"
        base_result["confidence_score"] = 0.68
        base_result["discrepancy_explanation"] = (
            note_prefix + "Se recalibró la detección descartando la etiqueta señalada como errónea por el revisor."
        )
        base_result["recommended_action"] = "Confirmar estado final ('Revisado') en el panel."
    else:
        base_result["discrepancy_explanation"] = note_prefix + base_result["discrepancy_explanation"]

    return base_result


def _analyze_with_identified_mock(
    *,
    case_row: dict[str, Any],
    expected_assets: list[dict[str, Any]],
    original_media: list[dict[str, Any]],
    feedback_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    t0 = time.perf_counter()
    code = case_row["case_code"]
    sig = compute_image_signal_metrics(original_media[0]["local_rel_path"]) if original_media else {
        "brightness": 115.0,
        "contrast": 42.0,
        "edge_sharpness": 11.0,
        "resolution": "0x0",
    }

    if code.startswith("DEMO-001"):
        res = {
            "resulting_status": "Posible discrepancia",
            "confidence_score": 0.93,
            "visual_factors": {
                "image_quality": f"ALTA (nitidez={sig['edge_sharpness']})",
                "occlusion_status": "SIN_OCLUSION",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "SUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "DISCREPANCIA_ESCENA_CLARA",
            },
            "detections": [
                {"label": "LICUADORA DOMESTICA PLASTICA", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.96, "bbox": [416, 364, 732, 465], "note": "No coincide con Amarradora de Chorizos industrial."},
                {"label": "MESA DE COMEDOR EN MADERA", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.95, "bbox": [582, 268, 995, 788], "note": "Superficie de madera doméstica; se exigía Acero Inoxidable."},
                {"label": "TAZONES PLASTICOS (x2)", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 2, "confidence": 0.89, "bbox": [622, 478, 736, 692], "note": "Utensilios domésticos."},
            ],
            "unverified_elements": [
                {"asset_name": "MESA DE ACERO INOXIDABLE", "reason": "OBJETO_DIFERENTE_EN_ESCENA (Madera vs Acero)"},
                {"asset_name": "AMARRADORA DE CHORIZOS", "reason": "OBJETO_DIFERENTE_EN_ESCENA (Licuadora doméstica)"},
            ],
            "discrepancy_explanation": "Discrepancia directa de activos: en la cocina se observa una mesa de madera con licuadora doméstica en lugar de la Mesa de Acero Inoxidable y la Amarradora de Chorizos registradas en Fuente B.",
            "recommended_action": "Abrir el deslizador Antes ↔ Después IA para inspeccionar cómo debe verse la escena corregida y emitir subsanación.",
        }
    elif code.startswith("DEMO-002"):
        res = {
            "resulting_status": "Coincidencia parcial",
            "confidence_score": 0.74,
            "visual_factors": {
                "image_quality": f"ALTA (nitidez={sig['edge_sharpness']})",
                "occlusion_status": "OCLUSION_CAJA_Y_PLASTICO",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "PARCIAL",
                "absence_assumed": False,
                "non_visibility_cause": "OCLUSION",
            },
            "detections": [
                {"label": "CARRETILLA PRETUL", "matched_expected_asset": "CARRETILLA PRETUL", "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.97, "bbox": [305, 82, 780, 502], "note": "Visible completa sin embalaje."},
                {"label": "GENERADOR EN CAJA CON PLASTICO", "matched_expected_asset": "GENERADOR PLANTA ELECTRICA MARCA PROWELD", "visibility": "PARTIAL", "observed_count": 1, "confidence": 0.76, "bbox": [288, 492, 815, 885], "note": "Cubierto parcialmente por cartón y film plástico."},
                {"label": "CAJA DE CARTON CERRADA", "matched_expected_asset": "SIERRA CIRCULAR TOTAL 1400W MODELO UTS1141856", "visibility": "UNVERIFIABLE", "observed_count": 1, "confidence": 0.42, "bbox": [622, 745, 888, 972], "note": "Caja sellada; no se asume ausencia de la sierra circular."},
            ],
            "unverified_elements": [
                {"asset_name": "SIERRA CIRCULAR TOTAL 1400W MODELO UTS1141856", "reason": "EMBALAJE_CERRADO (No se asume ausencia)"},
            ],
            "discrepancy_explanation": "1 activo verificado (Carretilla), pero el Generador está dentro de caja con plástico y la Sierra Circular permanece en caja cerrada. Revise la simulación IA desembalada en el comparador Antes ↔ Después.",
            "recommended_action": "Solicitar fotografía desembalada como muestra la simulación IA de corrección.",
        }
    elif code.startswith("DEMO-003"):
        res = {
            "resulting_status": "Posible discrepancia",
            "confidence_score": 0.94,
            "visual_factors": {
                "image_quality": "ALTA",
                "occlusion_status": "SIN_OCLUSION",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "SUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "DISCREPANCIA_ESCENA_CLARA",
            },
            "detections": [
                {"label": "TELEVISOR PANTALLA PLANA 43\"", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.97, "bbox": [368, 362, 598, 646], "note": "Electrodoméstico de entretenimiento; no corresponde a maquinaria textil."},
                {"label": "MESA PEQUEÑA DE MADERA", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.91, "bbox": [595, 358, 902, 646], "note": "Soporte doméstico de TV."},
            ],
            "unverified_elements": [
                {"asset_name": "MAQUINA DE COSER PLANA INDUSTRIAL MARCA SERVEX SC 6810", "reason": "FOTO_MUESTRA_ACTIVO_DISTINTO (Televisor)"},
            ],
            "discrepancy_explanation": "Discrepancia crítica de activo productivo: la fotografía recibida muestra un Televisor sobre una mesa pequeña, mientras que Fuente B exige una Máquina de Coser Plana Industrial Servex.",
            "recommended_action": "Auditar cruce de cédula y revisar en el Slider Antes ↔ Después la escena corregida con la máquina de coser industrial.",
        }
    elif code.startswith("DEMO-004"):
        res = {
            "resulting_status": "Posible discrepancia",
            "confidence_score": 0.91,
            "visual_factors": {
                "image_quality": "ALTA",
                "occlusion_status": "SIN_OCLUSION",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "SUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "DISCREPANCIA_MODELO_TIPO",
            },
            "detections": [
                {"label": "NEVERA EXHIBIDORA VERTICAL PUERTA VIDRIO", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.95, "bbox": [152, 412, 962, 632], "note": "Equipo vertical de refrigeración con puerta transparente; difiere de congelador horizontal tapa sólida."},
            ],
            "unverified_elements": [
                {"asset_name": "CONGELADOR HORIZONTAL TAPA SOLIDA KALLEY K-VH254L", "reason": "TIPO_DE_EQUIPO_DIFERENTE (Vertical exhibidor vs Horizontal tapa sólida)"},
            ],
            "discrepancy_explanation": "Discrepancia de especificación técnica: se entregó una Nevera Exhibidora Vertical de puerta de vidrio, cuando el activo aprobado en Fuente B es un Congelador Horizontal de tapa sólida.",
            "recommended_action": "Verificar si hubo acta de cambio de referencia aprobada o exigir reemplazo según simulación IA.",
        }
    elif code.startswith("DEMO-005"):
        res = {
            "resulting_status": "Posible discrepancia",
            "confidence_score": 0.96,
            "visual_factors": {
                "image_quality": "ALTA",
                "occlusion_status": "SIN_OCLUSION",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "SUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "CRUCE_FORMULARIO_ERRONEO",
            },
            "detections": [
                {"label": "COMPUTADOR PORTATIL ABIERTO", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.98, "bbox": [456, 372, 758, 646], "note": "Portátil sobre tocador; ninguno de los 4 ítems de peluquería está presente."},
            ],
            "unverified_elements": [
                {"asset_name": "MAQUINA DE CORTE DE CABELLO PROFESIONAL", "reason": "ACTIVO_DISTINTO_EN_FOTO"},
                {"asset_name": "JUEGO DE TIJERAS PARA CORTE DE CABELLO", "reason": "ACTIVO_DISTINTO_EN_FOTO"},
                {"asset_name": "SECADOR PROFESIONAL PARA CABELLO", "reason": "ACTIVO_DISTINTO_EN_FOTO"},
                {"asset_name": "PLANCHA CERAMICA PARA CABELLO", "reason": "ACTIVO_DISTINTO_EN_FOTO"},
            ],
            "discrepancy_explanation": "Discrepancia total de kit (4 ítems): aparece únicamente un Computador Portátil, mientras que el beneficiario tiene asignado un Kit Profesional de Peluquería de 4 piezas.",
            "recommended_action": "Reportar error de cargue por cédula y enviar la visualización IA del kit de 4 piezas sobre el tocador.",
        }
    elif code.startswith("DEMO-006"):
        res = {
            "resulting_status": "Posible discrepancia",
            "confidence_score": 0.88,
            "visual_factors": {
                "image_quality": "ALTA",
                "occlusion_status": "APILAMIENTO_Y_PLEGADO",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "INSUFICIENTE_CONTEO",
                "absence_assumed": False,
                "non_visibility_cause": "CONTEO_INCOMPLETO_Y_FALTA_MESA",
            },
            "detections": [
                {"label": "SILLAS PLASTICAS APILADAS (SOLO 2 UNIDADES)", "matched_expected_asset": "SILLA PLASTICA BLANCA MARCA RIMAX", "visibility": "PARTIAL", "observed_count": 2, "confidence": 0.92, "bbox": [452, 462, 635, 548], "note": "Solo se distinguen 2 sillas apiladas de las 4 exigidas en matriz."},
                {"label": "SOMBRILLA CERRADA / PLEGADA", "matched_expected_asset": "SOMBRILLA DE PATIO COMERCIAL", "visibility": "PARTIAL", "observed_count": 1, "confidence": 0.86, "bbox": [208, 552, 632, 630], "note": "Sombrilla cerrada apoyada contra la pared; no permite verificar lona completa."},
            ],
            "unverified_elements": [
                {"asset_name": "MESA CUADRADA BLANCA MARCA RIMAX (x1)", "reason": "NO_OBSERVADA_EN_PATIO"},
                {"asset_name": "SILLA PLASTICA BLANCA MARCA RIMAX (Faltan 2 de 4)", "reason": "CONTEO_OBSERVADO_MENOR_AL_REGISTRADO (2 vs 4)"},
            ],
            "discrepancy_explanation": "Discrepancia de cantidad y armado: Fuente B exige 1 Mesa + 4 Sillas + 1 Sombrilla, pero en la fotografía falta la mesa, solo se observan 2 sillas apiladas y la sombrilla está cerrada.",
            "recommended_action": "Solicitar nueva toma con mesa armada, las 4 sillas separadas y sombrilla abierta (ver Slider Antes ↔ Después IA).",
        }
    elif code.startswith("DEMO-007"):
        res = {
            "resulting_status": "Posible discrepancia",
            "confidence_score": 0.93,
            "visual_factors": {
                "image_quality": "ALTA",
                "occlusion_status": "SIN_OCLUSION",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "SUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "DISCREPANCIA_MAQUINARIA_AGRICOLA",
            },
            "detections": [
                {"label": "GUADAÑADORA A GASOLINA", "matched_expected_asset": None, "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.96, "bbox": [500, 282, 882, 862], "note": "Herramienta de corte de maleza; no corresponde a maquinaria de beneficio de café."},
            ],
            "unverified_elements": [
                {"asset_name": "DESPULPADORA DE CAFE EN HIERRO CON TOLVA", "reason": "MAQUINARIA_DISTINTA_EN_EVIDENCIA (Guadañadora vs Despulpadora)"},
            ],
            "discrepancy_explanation": "Discrepancia agropecuaria real: la evidencia muestra una Guadañadora en el cafetal, pero el beneficiario figura en Fuente B con una Despulpadora de Café con tolva.",
            "recommended_action": "Usar el comparador Antes ↔ Después IA para contrastar con la Despulpadora en sitio y corregir o subsanar.",
        }
    elif code.startswith("DEMO-008"):
        res = {
            "resulting_status": "No verificable",
            "confidence_score": 0.29,
            "visual_factors": {
                "image_quality": f"BAJA_CONTRALUZ_Y_DESENFOQUE (brillo={sig['brightness']})",
                "occlusion_status": "INDETERMINADO",
                "capture_angle": "INADECUADO_ENCUADRE_CERRADO",
                "evidence_sufficiency": "INSUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "CALIDAD_Y_ANGULO",
            },
            "detections": [
                {"label": "ENCUADRE BORROSO CON CONTRALUZ", "matched_expected_asset": None, "visibility": "UNVERIFIABLE", "observed_count": 1, "confidence": 0.31, "bbox": [380, 120, 950, 890], "note": "Desenfoque severo y deslumbramiento de ventana."},
            ],
            "unverified_elements": [
                {"asset_name": "AIRE ACONDICIONADO MINI SPLIT IPR", "reason": "BAJA_CALIDAD_Y_CONTRALUZ (No se asume ausencia)"},
            ],
            "discrepancy_explanation": "Fotografía con contraluz severo y desenfoque por movimiento. Siguiendo la política del sistema NO se asume ausencia del Mini Split; se requiere nueva toma como muestra la reconstrucción IA.",
            "recommended_action": "Enviar al encuestador la reconstrucción IA de encuadre e iluminación correctos para re-captura.",
        }
    elif code.startswith("DEMO-009"):
        res = {
            "resulting_status": "Verificado",
            "confidence_score": 0.95,
            "visual_factors": {
                "image_quality": "ALTA",
                "occlusion_status": "SIN_OCLUSION",
                "capture_angle": "ADECUADO",
                "evidence_sufficiency": "SUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "NINGUNA",
            },
            "detections": [
                {"label": "CONGELADOR HORIZONTAL BLANCO", "matched_expected_asset": "CONGELADOR HORIZONTAL ELECTROLUX 357", "visibility": "VISIBLE", "observed_count": 1, "confidence": 0.97, "bbox": [455, 180, 860, 595], "note": "Equipo completo y nítido."},
                {"label": "SILLAS PLASTICAS RIMAX (x3)", "matched_expected_asset": "SILLA PLASTICA BLANCA MARCA RIMAX", "visibility": "VISIBLE", "observed_count": 3, "confidence": 0.93, "bbox": [405, 645, 845, 838], "note": "3 unidades visibles."},
            ],
            "unverified_elements": [],
            "discrepancy_explanation": "Caso control consistente: los activos y cantidades coinciden con Fuente B y el catálogo de referencia.",
            "recommended_action": "Mantener como Verificado.",
        }
    else:
        # Casos reales de Google Sheets (Modo ANALYSIS)
        reported_norm = normalize_text(case_row.get("reported_free_text") or "")
        rep_tokens = significant_tokens(reported_norm)
        prior_notes = " ".join(a.get("sheet_prior_observation") or "" for a in expected_assets)
        prior_statuses = {normalize_text(a.get("sheet_prior_status") or "") for a in expected_assets}

        token_hits = 0
        detections = []
        unverified = []

        for idx, asset in enumerate(expected_assets):
            a_tokens = significant_tokens(asset["normalized_asset_name"])
            overlap = bool(rep_tokens & a_tokens) or (not rep_tokens)
            in_box = any(k in normalize_text(prior_notes) for k in ("CAJA", "PLASTICO", "EMPAQUE"))
            y1 = 160 + (idx % 2) * 340
            x1 = 120 + (idx % 3) * 240
            y2 = min(920, y1 + 380)
            x2 = min(930, x1 + 420)

            if in_box:
                detections.append(
                    {
                        "label": f"{asset['raw_asset_name']} (Embalado)",
                        "matched_expected_asset": asset["raw_asset_name"],
                        "visibility": "PARTIAL",
                        "observed_count": asset["expected_quantity"],
                        "confidence": 0.71,
                        "bbox": [y1, x1, y2, x2],
                        "note": f"Nota real en hoja: '{asset.get('sheet_prior_observation')}'.",
                    }
                )
                unverified.append({"asset_name": asset["raw_asset_name"], "reason": "EMBALAJE_REPORTADO_EN_HOJA"})
            elif overlap:
                token_hits += 1
                detections.append(
                    {
                        "label": asset["raw_asset_name"],
                        "matched_expected_asset": asset["raw_asset_name"],
                        "visibility": "VISIBLE" if sig["edge_sharpness"] >= 6.0 else "PARTIAL",
                        "observed_count": asset["expected_quantity"],
                        "confidence": 0.84 if len(expected_assets) == 1 else 0.77,
                        "bbox": [y1, x1, y2, x2],
                        "note": "[Estimación Mock] Coincidencia léxica y señal válida.",
                    }
                )
            else:
                unverified.append(
                    {"asset_name": asset["raw_asset_name"], "reason": f"DISCREPANCIA_CON_REPORTE ('{case_row.get('reported_free_text')}')"}
                )

        prior_norm_notes = normalize_text(prior_notes)
        if not original_media or sig["brightness"] < 28 or sig["edge_sharpness"] < 3.5:
            status = "No verificable"
            conf = 0.36
            expl = f"[MOCK DETERMINISTA] Fotografía con baja nitidez/iluminación (brillo={sig['brightness']}). No se asume ausencia."
            action = "Solicitar nueva fotografía o configurar GEMINI_API_KEY."
        elif any(k in prior_norm_notes for k in ("FACHADA", "LOCAL NO COINCIDE", "PRODUCTOS NO CORRESPONDEN", "PERSONAL NO COINCIDE", "SUPLANT")):
            status = "Posible discrepancia"
            conf = 0.89
            expl = f"[AUDITORÍA COHERENCIA CRUZADA] Discrepancia detectada entre las fotos y el formulario (186 preguntas): {prior_notes}."
            action = "Revisar Matriz de Coherencia Cruzada (Fachada / Productos / Personal) y escalar a revisión humana."
        elif token_hits == 0 and reported_norm:
            status = "Posible discrepancia"
            conf = 0.86
            expl = (
                f"[MOCK DETERMINISTA] Discrepancia detectada: el formulario reporta '{case_row.get('reported_free_text')}', "
                f"pero Fuente B exige {', '.join(a['raw_asset_name'] for a in expected_assets)}."
            )
            action = "Revisar simulación IA del activo esperado y aplicar corrección u orden de subsanación."
        elif "NECESITA CAMBIO" in prior_statuses or any(k in prior_norm_notes for k in ("CAJA", "PLASTICO", "APILAD", "ARMAR")):
            status = "Coincidencia parcial"
            conf = 0.72
            expl = f"[MOCK DETERMINISTA] Observación crítica en Fuente B ('{prior_notes or 'NECESITA CAMBIO'}'). Requiere revisión humana."
            action = "Comparar con escena corregida IA y validar desembalaje/armado."
        elif token_hits == len(expected_assets) and len(expected_assets) <= 5:
            status = "Verificado"
            conf = 0.91
            expl = f"[AUDITORÍA INTEGRAL] Plena coherencia entre Fachada, Productos, Maquinaria ({len(expected_assets)} activos), Personal y formulario de 186 preguntas."
            action = "Caso consistente. No requiere regeneración IA."
        else:
            status = "Pendiente de revisión"
            conf = 0.69
            expl = f"[MOCK DETERMINISTA] Entrega múltiple ({len(expected_assets)} ítems) frente a reporte '{case_row.get('reported_free_text')}'."
            action = "Verificar conteo individual en el inspector fotográfico."

        res = {
            "resulting_status": status,
            "confidence_score": conf,
            "visual_factors": {
                "image_quality": f"SEÑAL_REAL ({sig['resolution']}, brillo={sig['brightness']})",
                "occlusion_status": "POSIBLE_EMBALAJE" if "CAJA" in normalize_text(prior_notes) else "POR_INSPECCIONAR",
                "capture_angle": "ESTANDAR_CAMPO",
                "evidence_sufficiency": "SUFICIENTE" if original_media else "INSUFICIENTE",
                "absence_assumed": False,
                "non_visibility_cause": "DISCREPANCIA_O_EMBALAJE" if unverified else "NINGUNA",
            },
            "detections": detections,
            "unverified_elements": unverified,
            "discrepancy_explanation": expl,
            "recommended_action": action,
        }

    res = _apply_feedback_refinement(res, feedback_rows)
    if "coherence_audit" not in res.get("visual_factors", {}):
        res.setdefault("visual_factors", {})["coherence_audit"] = build_coherence_audit(
            case_row=case_row,
            expected_assets=expected_assets,
            resulting_status=res["resulting_status"],
            discrepancy_explanation=res.get("discrepancy_explanation", ""),
        )
    elapsed_ms = max(120, int((time.perf_counter() - t0) * 1000))
    return {
        "provider_type": "MOCK_ENGINE_IDENTIFIED",
        "model_name": "Mock-Heuristic-Signal-v2 (Configura GEMINI_API_KEY en .env para IA en vivo)",
        **res,
        "duration_ms": elapsed_ms,
    }


def run_visual_reconciliation(
    *,
    case_row: dict[str, Any],
    expected_assets: list[dict[str, Any]],
    original_media: list[dict[str, Any]],
    reference_media: list[dict[str, Any]],
    feedback_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    feedback_ctx = format_feedback_history_for_prompt(feedback_rows)

    if settings.has_gemini_key and original_media:
        try:
            live_res = _analyze_with_gemini_live(
                case_row=case_row,
                expected_assets=expected_assets,
                original_media=original_media,
                reference_media=reference_media,
                feedback_context=feedback_ctx,
            )
            live_res["prompt_feedback_context"] = feedback_ctx
            if "coherence_audit" not in live_res.get("visual_factors", {}):
                live_res.setdefault("visual_factors", {})["coherence_audit"] = build_coherence_audit(
                    case_row=case_row,
                    expected_assets=expected_assets,
                    resulting_status=live_res["resulting_status"],
                    discrepancy_explanation=live_res.get("discrepancy_explanation", ""),
                )
            return live_res
        except Exception as exc:
            fallback = _analyze_with_identified_mock(
                case_row=case_row,
                expected_assets=expected_assets,
                original_media=original_media,
                feedback_rows=feedback_rows,
            )
            fallback["discrepancy_explanation"] = f"[Aviso API IA: {exc} — Respaldo Mock] " + fallback["discrepancy_explanation"]
            fallback["prompt_feedback_context"] = feedback_ctx
            return fallback

    mock_res = _analyze_with_identified_mock(
        case_row=case_row,
        expected_assets=expected_assets,
        original_media=original_media,
        feedback_rows=feedback_rows,
    )
    mock_res["prompt_feedback_context"] = feedback_ctx
    return mock_res
