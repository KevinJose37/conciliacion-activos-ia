"""
Motor de Corrección Visual IA (Image-to-Image / Escena Corregida):
- Genera imágenes fotográficas limpias de cuerpo completo (full-bleed, NUNCA capturas o collages de cajas)
  mostrando cómo se ve la escena del caso cuando los activos discrepantes u ocultos son corregidos.
- Cuando GEMINI_API_KEY está configurada: ejecuta edición multimodal real sobre la foto original
  con Gemini (`gemini-2.5-flash-image` / `imagen-3.0-generate-002`).
- Mientras no hay API key: sirve las escenas editadas por IA pre-generadas con Antigravity
  (misma habitación/patio/finca con el activo corregido) selladas con etiqueta discreta permanente.
"""
import io
import random
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter

from backend.config import ILLUSTRATIVE_DIR, STORAGE_DIR, settings
from backend.services.media_store import AI_DISCLAIMER_TEXT, compute_sha256, stamp_illustrative_banner
from backend.services.normalizer import normalize_text

NATURAL_MOBILE_PHOTO_REALISM_PROMPT = """
SYSTEM PROMPT — NATURAL MOBILE PHOTO REALISM:
- Priority: Authentic photographic realism of an ordinary consumer smartphone photo (480p-720p aesthetic, as if captured casually and compressed/shared through WhatsApp), NOT visual perfection or studio polish.
- Camera & Quality: Natural softness, imperfect sharpness, slight sensor noise, subtle compression artifacts, moderate dynamic range (NO HDR, NO oversharpening, NO micro-contrast, NO synthetic AI gloss).
- Lighting: Match the exact imperfect ambient illumination of the scene (ceiling/fluorescent/LED/window/overcast daylight). NO cinematic lighting, NO studio lighting, NO dramatic rim lighting, NO teal-and-orange grading.
- Imperfections & Materials: Slightly uneven placement, natural real-world wear, minor smudges/dust, realistic dull reflections, believable everyday textures. Avoid perfectly symmetrical, overly clean, or render-like surfaces.
- Photographic authenticity > visual beauty. Natural camera imperfections > AI perfection. Everyday documentation > cinematic composition.
""".strip()

SEED_DIR = STORAGE_DIR / "seed_assets"

# Mapa directo por código de caso Demo a su escena editada con IA (misma escena exacta corregida)
DEMO_SCENE_EDITS: dict[str, str] = {
    "DEMO-001": "pair1_corrected.jpg",
    "DEMO-002": "pair2_corrected.jpg",
    "DEMO-003": "pair3_corrected.jpg",
    "DEMO-004": "pair4_corrected.jpg",
    "DEMO-005": "pair5_corrected.jpg",
    "DEMO-006": "pair6_corrected.jpg",
    "DEMO-007": "pair7_corrected.jpg",
    "DEMO-008": "pair8_corrected.jpg",
    "REAL-782753": "real_782753_estufa.jpg",
}

# Mapa por activos exigidos en Fuente B (para casos reales de Google Sheets o nuevos casos)
ASSET_KEYWORDS_TO_AI_IMAGE: list[tuple[list[str], str]] = [
    (["AMARRADORA", "MESA DE ACERO"], "pair1_corrected.jpg"),
    (["CARRETILLA", "GENERADOR", "PROWELD"], "pair2_corrected.jpg"),
    (["COSER", "FILETEADORA", "SERVEX"], "pair3_corrected.jpg"),
    (["CONGELADOR HORIZONTAL", "KALLEY"], "pair4_corrected.jpg"),
    (["CABELLO", "TIJERAS", "SECADOR", "PLANCHA PARA CABELLO"], "pair5_corrected.jpg"),
    (["SOMBRILLA", "SILLAS CON BRAZO", "MESA DE ARMAR", "MESA CUADRADA"], "pair6_corrected.jpg"),
    (["DESPULPADORA"], "pair7_corrected.jpg"),
    (["AIRE ACONDICIONADO", "MINI SPLIT"], "pair8_corrected.jpg"),
    (["FUMIGADORA ESTACIONARIA", "ESTACIONARIA FORTE"], "ill_fumigadora_estacionaria.jpg"),
    (["CARRO DE COMIDA", "FREIDORA", "PARRILLA"], "ill_carro_comida_rapida.jpg"),
    (["BEBEDERO", "COMEDERO", "POLLO"], "ill_avicola_bebederos_comederos.jpg"),
    (["GUADANADORA", "GUADANA", "HIDROLAVADORA"], "ill_guadanadora_hidrolavadora.jpg"),
    (["CONGELADOR"], "ref_congelador.jpg"),
]


def build_default_discrepancy_prompt(
    case_row: dict[str, Any],
    expected_assets: list[dict[str, Any]],
    goal: str = "ESCENA_ESPERADA",
) -> str:
    items_str = ", ".join(f"{a['expected_quantity']}x {a['raw_asset_name']}" for a in expected_assets)
    reported = case_row.get("reported_free_text") or "activo no coincidente"
    if goal == "GUIA_TOMA_CAMPO":
        return (
            f"Editar/reconstruir escena fotográfica corrigiendo encuadre e iluminación: mostrar {items_str} "
            f"completamente fuera de cajas, separados para conteo individual y sin contraluz."
        )
    return (
        f"Editar la fotografía de entrega conservando el mismo espacio físico pero reemplazando '{reported}' "
        f"por los activos correctos exigidos en Fuente B: {items_str}, desembalados y claramente visibles."
    )


def apply_mobile_whatsapp_optics(src_path: Path, dst_path: Path) -> None:
    """
    Aplica un acabado óptico realista de cámara de celular compartida por WhatsApp (calidad 420p-720p):
    - Resolución nativa vertical (~768x1024 o 600x800).
    - Suavidad óptica sutil de sensor móvil + grano digital natural.
    - Compresión JPEG 4:2:0 (calidad 64) para eliminar el acabado sintético de IA.
    """
    with Image.open(src_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        # Escalar a dimensiones típicas de foto vertical de celular por WhatsApp (máx 800-960px)
        max_dim = 800
        if max(w, h) > max_dim:
            scale = max_dim / max(w, h)
            rgb = rgb.resize((int(w * scale), int(h * scale)), Image.Resampling.BILINEAR)

        # Suavidad sutil de sensor móvil + ruido digital realista
        rgb = rgb.filter(ImageFilter.GaussianBlur(radius=0.4))
        pixels = list(rgb.getdata())
        rng = random.Random(42)
        noisy = []
        for r, g, b in pixels:
            d = rng.randint(-5, 5)
            noisy.append((
                max(0, min(255, r + d)),
                max(0, min(255, g + d)),
                max(0, min(255, b + d)),
            ))
        rgb.putdata(noisy)

        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=64, subsampling=2)
        buf.seek(0)
        with Image.open(buf) as compressed:
            compressed.convert("RGB").save(dst_path, format="PNG")


def resolve_pregenerated_ai_scene(
    case_code: str,
    expected_assets: list[dict[str, Any]],
    custom_prompt: str = "",
) -> Path | None:
    # 1. Si es un caso Demo con edición image-to-image dedicada de la misma escena
    for prefix, fname in DEMO_SCENE_EDITS.items():
        if case_code.startswith(prefix):
            p = SEED_DIR / fname
            if p.exists():
                return p

    # 2. Buscar estrictamente sobre los activos exigidos en Fuente B
    expected_only = normalize_text(" ".join(a["raw_asset_name"] for a in expected_assets))
    for search_space in (expected_only, normalize_text(custom_prompt or "")):
        if not search_space:
            continue
        best_file: Path | None = None
        best_hits = 0
        for keywords, filename in ASSET_KEYWORDS_TO_AI_IMAGE:
            candidate = SEED_DIR / filename
            if not candidate.exists():
                continue
            hits = sum(1 for kw in keywords if normalize_text(kw) in search_space)
            if hits > best_hits:
                best_hits = hits
                best_file = candidate
        if best_file:
            return best_file

    # Nunca devolver una imagen aleatoria de otro activo (ej. carretilla para una estufa).
    # Si no coincide con ninguna escena pre-generada del activo real, devolver None.
    return None


def generate_discrepancy_visual(
    *,
    case_row: dict[str, Any],
    expected_assets: list[dict[str, Any]],
    originals: list[dict[str, Any]],
    references: list[dict[str, Any]],
    goal: str = "ESCENA_ESPERADA",
    custom_prompt: str | None = None,
) -> dict[str, Any]:
    """
    Genera una imagen fotográfica de corrección con IA (full-frame, sin collages tipo captura):
    - Con GEMINI_API_KEY activa: edita la foto original (image-to-image con gemini-2.5-flash-image)
      o genera con Imagen 3.
    - Sin API key aún: entrega la escena editada con IA por Antigravity correspondiente al caso,
      igualando dimensiones de la foto original cuando aplica para que el Slider Antes/Después encaje 1:1.
    """
    prompt_used = (custom_prompt or "").strip() or build_default_discrepancy_prompt(case_row, expected_assets, goal)
    out_name = f"aicorr_{case_row['case_code'].lower()}_{uuid.uuid4().hex[:6]}_ai_stamped.png"
    out_path = ILLUSTRATIVE_DIR / out_name

    orig_path = (STORAGE_DIR / originals[0]["local_rel_path"]) if originals else None
    provider_used = "ANTIGRAVITY_AI_SCENE_EDIT"

    # 1. Si el usuario configuró GEMINI_API_KEY: edición multimodal real image-to-image
    if settings.has_gemini_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=settings.gemini_api_key)
            raw_tmp = ILLUSTRATIVE_DIR / f"tmp_live_{uuid.uuid4().hex[:6]}.png"
            generated_bytes = None

            # Intentar primero edición multimodal (Foto Original + Foto Catálogo Fuente C)
            if orig_path and orig_path.exists():
                try:
                    ref_path = (STORAGE_DIR / references[0]["local_rel_path"]) if references else None
                    edit_contents: list[Any] = [Image.open(orig_path)]
                    fusion_hint = ""
                    if ref_path and ref_path.exists():
                        edit_contents.append(Image.open(ref_path))
                        fusion_hint = (
                            "\nYou are given TWO images:\n"
                            "- Image 1: The original beneficiary delivery photo (keep the exact same person, face, clothing, and room/background).\n"
                            "- Image 2: The official reference asset from the catalog.\n"
                            "FUSE both images seamlessly: keep the beneficiary and her exact room from Image 1, "
                            "and replace the incorrect item with the exact asset shown in Image 2."
                        )
                    edit_contents.append(
                        f"{NATURAL_MOBILE_PHOTO_REALISM_PROMPT}{fusion_hint}\n\nEDIT INSTRUCTION:\n{prompt_used}\n"
                        "Keep the exact same room/background, person, camera angle, and imperfect ambient lighting. No text overlays."
                    )
                    edit_resp = client.models.generate_content(
                        model="gemini-2.5-flash-image",
                        contents=edit_contents,
                        config=types.GenerateContentConfig(response_modalities=["IMAGE", "TEXT"]),
                    )
                    for part in edit_resp.candidates[0].content.parts:
                        if part.inline_data and part.inline_data.data:
                            generated_bytes = part.inline_data.data
                            provider_used = "GEMINI_FLASH_IMAGE_EDIT_LIVE"
                            break
                except Exception:
                    generated_bytes = None

            # Fallback a Imagen 3 si el modelo image-to-image no devolvió bytes
            if not generated_bytes:
                res = client.models.generate_images(
                    model=settings.ai_image_model,
                    prompt=f"{NATURAL_MOBILE_PHOTO_REALISM_PROMPT}\n\nSCENE:\n{prompt_used}\nOrdinary casual WhatsApp smartphone photo, vertical 3:4, no text overlays.",
                    config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio="3:4"),
                )
                if res.generated_images:
                    generated_bytes = res.generated_images[0].image.image_bytes
                    provider_used = "GEMINI_IMAGEN_LIVE"

            if generated_bytes:
                raw_tmp.write_bytes(generated_bytes)
                opt_tmp = ILLUSTRATIVE_DIR / f"tmp_opt_{uuid.uuid4().hex[:6]}.png"
                apply_mobile_whatsapp_optics(raw_tmp, opt_tmp)
                stamp_illustrative_banner(opt_tmp, out_path)
                raw_tmp.unlink(missing_ok=True)
                opt_tmp.unlink(missing_ok=True)
        except Exception:
            provider_used = "ANTIGRAVITY_AI_SCENE_EDIT"

    # 2. Sin API Key (modo Antigravity pre-generado): usar la imagen real editada por IA
    if not out_path.exists():
        scene_src = resolve_pregenerated_ai_scene(case_row["case_code"], expected_assets, prompt_used)
        if scene_src and scene_src.exists():
            # Ajustar a la misma resolución exacta de la foto original si existe para encaje 1:1 en el Slider Antes/Después
            if orig_path and orig_path.exists():
                with Image.open(orig_path) as orig_im, Image.open(scene_src) as corr_im:
                    ow, oh = orig_im.size
                    if corr_im.size != (ow, oh):
                        resized_tmp = ILLUSTRATIVE_DIR / f"tmp_fit_{uuid.uuid4().hex[:6]}.png"
                        corr_im.convert("RGB").resize((ow, oh), Image.Resampling.LANCZOS).save(resized_tmp, format="PNG")
                        stamp_illustrative_banner(resized_tmp, out_path)
                        resized_tmp.unlink(missing_ok=True)
                    else:
                        stamp_illustrative_banner(scene_src, out_path)
            else:
                stamp_illustrative_banner(scene_src, out_path)
        elif references and (STORAGE_DIR / references[0]["local_rel_path"]).exists():
            stamp_illustrative_banner(STORAGE_DIR / references[0]["local_rel_path"], out_path)
            provider_used = "CATALOG_REF_STAMPED"

    if not out_path.exists():
        raise RuntimeError(
            "No existe una escena IA pre-generada para este activo específico. "
            "Configura GEMINI_API_KEY en .env para fusionar en vivo la foto original del beneficiario con el activo del catálogo."
        )

    sha = compute_sha256(out_path)
    with Image.open(out_path) as im:
        w, h = im.size

    return {
        "out_path": out_path,
        "local_rel_path": out_path.relative_to(STORAGE_DIR).as_posix(),
        "sha256_hash": sha,
        "width": w,
        "height": h,
        "file_size_bytes": out_path.stat().st_size,
        "provider_used": provider_used,
        "prompt_used": prompt_used,
        "disclaimer": AI_DISCLAIMER_TEXT,
    }
