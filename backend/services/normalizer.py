import difflib
import re
import unicodedata
from typing import Any

TYPO_REPLACEMENTS = {
    "MOTOCIERRA": "MOTOSIERRA",
    "CASWRA": "CASERA",
    "CAJAJ": "CAJA",
    "PLASTISCO": "PLASTICO",
    "TRASPORTE": "TRANSPORTE",
}

STOP_TOKENS = {"DE", "DEL", "LA", "EL", "LOS", "LAS", "PARA", "CON", "SIN", "MARCA", "MODELO", "TIPO", "Y", "EN"}


def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_cedula(raw: str | int | None) -> str:
    if raw is None:
        return ""
    return re.sub(r"\D", "", str(raw))


def normalize_text(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = strip_accents(str(raw)).upper()
    cleaned = re.sub(r"[^A-Z0-9\s\-\./]", " ", cleaned)
    tokens = [TYPO_REPLACEMENTS.get(tok, tok) for tok in cleaned.split()]
    return " ".join(tokens)


def significant_tokens(norm_name: str) -> set[str]:
    return {t for t in norm_name.split() if len(t) > 2 and t not in STOP_TOKENS}


def parse_cop_amount(raw: str | float | int | None) -> float:
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s or s.startswith("#"):
        return 0.0
    # Remove currency symbols and spaces
    s = re.sub(r"[^\d,\.\-]", "", s)
    if not s:
        return 0.0
    # Handle formats like 1,827,349 or 1,374,000.00
    if "," in s and "." in s:
        if s.rfind(".") > s.rfind(","):
            s = s.replace(",", "")
        else:
            s = s.replace(".", "").replace(",", ".")
    elif s.count(",") >= 2:
        s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts[-1]) == 3:
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_quantity(raw: str | int | None) -> int:
    if raw is None:
        return 1
    digits = re.sub(r"[^\d]", "", str(raw))
    if not digits:
        return 1
    val = int(digits)
    return max(1, val)


def extract_drive_file_id(url: str | None) -> str:
    if not url:
        return ""
    u = url.strip()
    patterns = [
        r"/file/d/([a-zA-Z0-9_-]{15,})",
        r"[?&]id=([a-zA-Z0-9_-]{15,})",
        r"/d/([a-zA-Z0-9_-]{15,})",
    ]
    for pat in patterns:
        m = re.search(pat, u)
        if m:
            return m.group(1)
    return ""


def match_catalog_asset(raw_name: str, catalog_by_norm: dict[str, dict[str, Any]]) -> tuple[dict[str, Any] | None, float]:
    """Cruza una denominación de Fuente B con el catálogo de Fuente C (exacto o difuso)."""
    norm = normalize_text(raw_name)
    if not norm:
        return None, 0.0

    if norm in catalog_by_norm:
        return catalog_by_norm[norm], 1.0

    target_tokens = significant_tokens(norm)
    best_item = None
    best_score = 0.0

    for cat_norm, item in catalog_by_norm.items():
        cat_tokens = significant_tokens(cat_norm)
        token_overlap = 0.0
        if target_tokens and cat_tokens:
            inter = len(target_tokens & cat_tokens)
            union = len(target_tokens | cat_tokens)
            token_overlap = inter / union if union else 0.0
            # Boost when primary noun (first token) matches
            if norm.split()[0] == cat_norm.split()[0]:
                token_overlap = min(1.0, token_overlap + 0.22)

        seq_ratio = difflib.SequenceMatcher(None, norm, cat_norm).ratio()
        combined = (0.62 * token_overlap) + (0.38 * seq_ratio)
        if combined > best_score:
            best_score = combined
            best_item = item

    if best_score >= 0.48:
        return best_item, round(best_score, 3)
    return None, round(best_score, 3)
