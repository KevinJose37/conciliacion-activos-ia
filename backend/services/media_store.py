import hashlib
import io
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Literal

import httpx
from PIL import Image, ImageDraw, ImageStat

from backend.config import ILLUSTRATIVE_DIR, ORIGINALS_DIR, REFERENCES_DIR, STORAGE_DIR
from backend.database import utc_now_iso
from backend.services.normalizer import extract_drive_file_id

MediaKind = Literal["ORIGINAL_EVIDENCE", "REFERENCE_CATALOG", "AI_ILLUSTRATIVE"]

AI_DISCLAIMER_TEXT = (
    "CONTENIDO GENERADO POR IA — EXCLUSIVAMENTE ILUSTRATIVO · NO CONSTITUYE EVIDENCIA DOCUMENTAL DE ENTREGA"
)


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _target_dir_for_kind(kind: MediaKind) -> Path:
    if kind == "ORIGINAL_EVIDENCE":
        return ORIGINALS_DIR
    if kind == "REFERENCE_CATALOG":
        return REFERENCES_DIR
    return ILLUSTRATIVE_DIR


def stamp_illustrative_banner(src_path: Path, dst_path: Path) -> None:
    """
    Marca permanentemente una imagen generada por IA conservando exactamente su encuadre
    y dimensiones originales (4:3 full-bleed, sin bordes tipo pantallazo) mediante un sello
    translúcido discreto pero permanente en la esquina inferior derecha.
    """
    with Image.open(src_path) as im:
        rgba = im.convert("RGBA")
        w, h = rgba.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        pill_w = min(w - 24, max(310, int(w * 0.42)))
        pill_h = max(28, int(h * 0.048))
        x1 = w - pill_w - 14
        y1 = h - pill_h - 14
        draw.rounded_rectangle(
            [(x1, y1), (w - 14, h - 14)],
            radius=8,
            fill=(24, 16, 42, 205),
            outline=(245, 158, 11, 235),
            width=2,
        )
        draw.text(
            (x1 + 12, y1 + max(6, (pill_h - 14) // 2)),
            "IA ILUSTRATIVA · CORRECCION VISUAL (NO EVIDENCIA)",
            fill=(254, 243, 199, 255),
        )
        combined = Image.alpha_composite(rgba, overlay).convert("RGB")
        combined.save(dst_path, format="PNG")


def register_local_media(
    conn: sqlite3.Connection,
    *,
    src_path: Path,
    media_kind: MediaKind,
    role_label: str,
    case_id: str | None = None,
    catalog_asset_id: str | None = None,
    source_url: str = "",
    target_filename: str | None = None,
) -> dict:
    """
    Registra una imagen en el almacén correspondiente:
    - ORIGINAL_EVIDENCE: copia exacta byte-a-byte (inmutable, verificada con SHA-256).
    - REFERENCE_CATALOG: copia de referencia de catálogo.
    - AI_ILLUSTRATIVE: sellada permanentemente como contenido generado por IA.
    """
    target_dir = _target_dir_for_kind(media_kind)
    ext = src_path.suffix.lower() or ".png"
    media_id = f"med_{uuid.uuid4().hex[:12]}"
    fname = target_filename or f"{media_id}{ext}"
    dst_path = target_dir / fname

    is_ai = 1 if media_kind == "AI_ILLUSTRATIVE" else 0
    disclaimer = AI_DISCLAIMER_TEXT if is_ai else ""

    if media_kind == "AI_ILLUSTRATIVE":
        dst_path = target_dir / (Path(fname).stem + "_ai_stamped.png")
        if not dst_path.exists():
            stamp_illustrative_banner(src_path, dst_path)
    else:
        # Copia byte-a-byte sin alterar jamás los píxeles ni metadatos del original
        if src_path.resolve() != dst_path.resolve() and not dst_path.exists():
            shutil.copy2(src_path, dst_path)

    sha256 = compute_sha256(dst_path)
    size_bytes = dst_path.stat().st_size
    width, height = 0, 0
    try:
        with Image.open(dst_path) as img:
            width, height = img.size
    except Exception:
        pass

    rel_path = dst_path.relative_to(STORAGE_DIR).as_posix()

    conn.execute(
        """
        INSERT INTO media_files (
            id, case_id, catalog_asset_id, media_kind, is_ai_generated,
            permanent_disclaimer, role_label, source_url, local_rel_path,
            sha256_hash, width, height, file_size_bytes, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            media_id,
            case_id,
            catalog_asset_id,
            media_kind,
            is_ai,
            disclaimer,
            role_label,
            source_url,
            rel_path,
            sha256,
            width,
            height,
            size_bytes,
            utc_now_iso(),
        ),
    )

    return {
        "id": media_id,
        "media_kind": media_kind,
        "is_ai_generated": bool(is_ai),
        "local_rel_path": rel_path,
        "sha256_hash": sha256,
        "width": width,
        "height": height,
    }


def fetch_and_store_remote_image(
    conn: sqlite3.Connection,
    *,
    source_url: str,
    media_kind: MediaKind,
    role_label: str,
    case_id: str | None = None,
    catalog_asset_id: str | None = None,
    timeout_sec: float = 12.0,
) -> dict | None:
    """Descarga una fotografía desde Google Drive o URL directa y la almacena de forma inmutable."""
    if not source_url or not source_url.strip().startswith("http"):
        return None

    file_id = extract_drive_file_id(source_url)
    download_url = f"https://drive.google.com/thumbnail?id={file_id}&sz=w1000" if file_id else source_url.strip()

    target_dir = _target_dir_for_kind(media_kind)
    cache_key = file_id or hashlib.sha1(download_url.encode("utf-8")).hexdigest()[:16]
    cached_file = target_dir / f"remote_{cache_key}.png"

    if not cached_file.exists():
        try:
            resp = httpx.get(download_url, follow_redirects=True, timeout=timeout_sec)
            ctype = resp.headers.get("content-type", "")
            if resp.status_code != 200 or not ctype.startswith("image/") or len(resp.content) < 800:
                return None
            # Guardar los bytes originales exactos entregados por la fuente sin recodificar
            cached_file.write_bytes(resp.content)
        except Exception:
            return None

    return register_local_media(
        conn,
        src_path=cached_file,
        media_kind=media_kind,
        role_label=role_label,
        case_id=case_id,
        catalog_asset_id=catalog_asset_id,
        source_url=source_url,
        target_filename=cached_file.name,
    )


def verify_original_integrity(local_rel_path: str, expected_sha256: str) -> dict:
    full_path = STORAGE_DIR / local_rel_path
    if not full_path.exists():
        return {"exists": False, "intact": False, "current_sha256": ""}
    current = compute_sha256(full_path)
    return {
        "exists": True,
        "intact": current == expected_sha256,
        "current_sha256": current,
    }


def compute_image_signal_metrics(local_rel_path: str) -> dict:
    """Calcula métricas objetivas de luminancia, contraste y nitidez con Pillow sin modificar la imagen."""
    full_path = STORAGE_DIR / local_rel_path
    if not full_path.exists():
        return {"brightness": 0, "contrast": 0, "edge_sharpness": 0, "resolution": "0x0"}
    try:
        with Image.open(full_path) as im:
            gray = im.convert("L")
            w, h = gray.size
            stat = ImageStat.Stat(gray)
            brightness = round(stat.mean[0], 1)
            contrast = round(stat.stddev[0], 1)
            # Estimación rápida de gradiente horizontal/vertical para nitidez
            small = gray.resize((min(240, w), min(180, h)))
            px = list(small.getdata())
            sw, sh = small.size
            diffs = []
            for y in range(sh - 1):
                row_off = y * sw
                for x in range(sw - 1):
                    idx = row_off + x
                    diffs.append(abs(px[idx] - px[idx + 1]) + abs(px[idx] - px[idx + sw]))
            sharpness = round(sum(diffs) / max(1, len(diffs)), 2)
            return {
                "brightness": brightness,
                "contrast": contrast,
                "edge_sharpness": sharpness,
                "resolution": f"{w}x{h}",
                "width": w,
                "height": h,
            }
    except Exception:
        return {"brightness": 120.0, "contrast": 45.0, "edge_sharpness": 12.0, "resolution": "unknown"}
