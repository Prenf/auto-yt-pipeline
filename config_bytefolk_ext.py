from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import config as base_config

# ---------------------------------------------------------------------------
# 1. FEATURE FLAGS (tutti spenti di default: retrocompatibilita 100%)
# ---------------------------------------------------------------------------
def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


BYTEFOLK_EXT_ENABLED = _env_bool("BYTEFOLK_EXT_ENABLED", False)
ENABLE_WATERMARK = _env_bool("BYTEFOLK_ENABLE_WATERMARK", BYTEFOLK_EXT_ENABLED)
ENABLE_HYBRID_CAST = _env_bool("BYTEFOLK_ENABLE_HYBRID_CAST", BYTEFOLK_EXT_ENABLED)
ENABLE_HUMANIZER = _env_bool("BYTEFOLK_ENABLE_HUMANIZER", BYTEFOLK_EXT_ENABLED)
ENABLE_TOPIC_EXPANSION = _env_bool("BYTEFOLK_ENABLE_TOPIC_EXPANSION", BYTEFOLK_EXT_ENABLED)
ALLOW_SPOKEN_BRAND_MENTION = _env_bool("BYTEFOLK_ALLOW_SPOKEN_BRAND", False)

# ---------------------------------------------------------------------------
# 2. LOCK BRAND & WATERMARK (ZERO mutazioni, ZERO riscritture LLM)
# ---------------------------------------------------------------------------
BRAND_NAME: str = "Bytefolk"  # COSTANTE IMMUTABILE: non tradurre/abbreviare/modificare

BRANDING_DIR: Path = base_config.ASSETS_DIR / "branding"
WATERMARK_PNG_PATH: Path = BRANDING_DIR / "watermark.png"
WATERMARK_SVG_PATH: Path = BRANDING_DIR / "watermark.svg"
CHARACTERS_DIR: Path = base_config.ASSETS_DIR / "characters"
CAST_DIR: Path = CHARACTERS_DIR / "cast"
GUESTS_CATALOG_PATH: Path = CHARACTERS_DIR / "guests" / "catalog.json"
EXT_SCHEMA_PATH: Path = base_config.SCHEMAS_DIR / "episode_bytefolk_ext.json"

# Approssimazioni visive ricavate dal banner BYTEFOLK — tarabili liberamente
BRAND_PALETTE: dict[str, str] = {
    "bg_charcoal": "#141517",      # sfondo scuro del banner (approssimazione)
    "bg_surface": "#1B222C",       # pannelli flat puliti (approssimazione)
    "ink_outline": "#0B0E14",      # contorno scuro cartoon-stickman (assunzione)
    "mascot_teal": "#18B8AC",      # corpo mascotte Bytefolk (approssimazione)
    "accent_amber": "#F4B429",     # antenna/piedini/micro-barre (approssimazione)
    "accent_orange": "#E88D2A",    # riflesso piedi/outlier (approssimazione)
    "wordmark_white": "#F5F7FA",   # wordmark bianco pulito (approssimazione)
    "muted_slate": "#94A3B8",      # testi secondari / crowd neutra
    "cast_skeptic": "#A78BFA",     # codice colore Skeptic (assunzione)
    "cast_engineer": "#38BDF8",    # codice colore Engineer (assunzione)
    "border_hud": "#2B3748",       # bordi badge HUD
}

# Posizioni/scala/opacita IDENTICHE su ogni frame ed episodio
WATERMARK_LOCK: dict[str, dict[str, Any]] = {
    "short_9_16": {
        "anchor": "top_left",     # evita pulsanti a destra e titolo/sottotitoli in basso
        "pad_x": 52,
        "pad_y": 138,
        "width_px": 210,
        "opacity": 0.80,
        "font_size": 30,
    },
    "long_16_9": {
        "anchor": "top_right",    # evita barra di avanzamento e schede finali in basso
        "pad_x": 44,
        "pad_y": 32,
        "width_px": 230,
        "opacity": 0.78,
        "font_size": 30,
    },
}

# ---------------------------------------------------------------------------
# 3. WEIGHTED HYBRID STYLE LOCK (assunzioni parametriche per ref. 38908.mp4 mancante)
# ---------------------------------------------------------------------------
STYLE_WEIGHTS: dict[str, float] = {
    "primary_geometric_hud": 0.65,   # target 60-70% (stile pulito geometric/pill + HUD)
    "secondary_toon_stickman": 0.23, # target 20-25% (contorni ink + espressioni + crowd)
    "accent_comic_framing": 0.12,    # target 5-15% (solo beat cold-open o metafore)
}

COMIC_ACCENT_MAX_RATIO: float = 0.15
CROWD_MAX_DENSITY: dict[str, int] = {
    "short_9_16": 12,
    "long_16_9": 24,
}

# ---------------------------------------------------------------------------
# 4. CAST FISSO (4 ruoli distinti, parti/pose modulari)
# ---------------------------------------------------------------------------
FIXED_CAST: dict[str, dict[str, Any]] = {
    "explainer": {
        "display_label": "Explainer",
        "primary_color": BRAND_PALETTE["mascot_teal"],
        "accent_color": BRAND_PALETTE["accent_amber"],
        "prop": "tablet",
        "glasses": False,
        "headphones": False,
        "cap": False,
    },
    "skeptic": {
        "display_label": "Skeptic",
        "primary_color": BRAND_PALETTE["cast_skeptic"],
        "accent_color": BRAND_PALETTE["wordmark_white"],
        "prop": "none",
        "glasses": True,
        "headphones": False,
        "cap": False,
    },
    "engineer": {
        "display_label": "Engineer",
        "primary_color": BRAND_PALETTE["cast_engineer"],
        "accent_color": BRAND_PALETTE["accent_amber"],
        "prop": "clipboard",
        "glasses": False,
        "headphones": True,
        "cap": False,
    },
    "optimist": {
        "display_label": "Optimist",
        "primary_color": BRAND_PALETTE["accent_amber"],
        "accent_color": BRAND_PALETTE["accent_orange"],
        "prop": "gesture_up",
        "glasses": False,
        "headphones": False,
        "cap": True,
    },
}

# ---------------------------------------------------------------------------
# 5. HUMANIZER & TOPIC EXPANSION BOUNDS
# ---------------------------------------------------------------------------
HUMANIZER_MIN_COOLDOWN_RUNS_SPOKEN_BRAND: int = 3
CORE_POOL_MIN_RATIO: float = 0.55        # mantiene identita Tech/Science/Data
ADJACENT_POOL_MAX_RATIO: float = 0.45    # evita deriva tematica fuori nicchia
TOPIC_LOOKBACK_WINDOW: int = 12          # ultimi N video valutati per bilanciare i pool
