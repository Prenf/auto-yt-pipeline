from __future__ import annotations

import os
from pathlib import Path

import config as base_config
import config_bytefolk_ext as ext1


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# 1. FEATURE FLAGS (tutti spenti di default: retrocompatibilita 100%)
# ---------------------------------------------------------------------------
BYTEFOLK_EXT_V2_ENABLED: bool = _env_bool("BYTEFOLK_EXT_V2_ENABLED", False)
ENABLE_ANALYTICS_LOOP: bool = _env_bool("BYTEFOLK_ENABLE_ANALYTICS_LOOP", BYTEFOLK_EXT_V2_ENABLED)
ENABLE_FIXED_DESCRIPTION: bool = _env_bool("BYTEFOLK_ENABLE_FIXED_DESCRIPTION", BYTEFOLK_EXT_V2_ENABLED)
ENABLE_SPOKEN_SUBSCRIBE: bool = _env_bool("BYTEFOLK_ENABLE_SPOKEN_SUBSCRIBE", False)

# Brand lock ereditato dalla Patch 1 (mai riscrivere o tradurre)
BRAND_NAME: str = ext1.BRAND_NAME
if BRAND_NAME != "Bytefolk":
    raise ValueError(f"Brand lock violation: expected 'Bytefolk', got {BRAND_NAME!r}")

# ---------------------------------------------------------------------------
# 2. SEZIONE 4B — ANALYTICS & GUARDRAILED SELF-TUNING LOOP
# ---------------------------------------------------------------------------
ANALYTICS_WINDOWS_HOURS: dict[str, int] = {
    "24h": 24,
    "72h": 72,
    "14d": 336,
}

# Nessuna soglia assoluta hardcodata ("primo video >= X views").
# La classificazione usa SOLO la mediana mobile dello stesso formato.
MIN_BASELINE_SAMPLES: int = 5
UNDERPERFORM_RATIO: float = 0.65
OUTLIER_RATIO: float = 1.60

# Pesi dei segnali (rinormalizzati automaticamente se una metrica e None)
SIGNAL_WEIGHTS: dict[str, float] = {
    "early_retention_pct": 0.35,
    "watch_time_ratio": 0.30,
    "ctr_pct": 0.20,
    "views": 0.15,
}

# Limiti di sicurezza (step massimo, clamp, cooldown)
MAX_WEIGHT_STEP: float = 0.08
POOL_WEIGHT_MIN: float = 0.50
POOL_WEIGHT_MAX: float = 1.50
ADJACENT_MAX_RATIO_MIN: float = 0.25
ADJACENT_MAX_RATIO_MAX: float = 0.50
PACING_MULT_MIN: float = 0.85
PACING_MULT_MAX: float = 1.10
PACING_STEP: float = 0.03
TUNING_COOLDOWN_HOURS: int = 72
CONSECUTIVE_UNDERPERFORM_FOR_COOLDOWN: int = 2
FORMAT_COOLDOWN_DAYS: int = 2

ALLOWED_HOOK_FRAMES: tuple[str, ...] = (
    "contrast_stat",
    "paradox_open",
    "baseline_gap",
    "postmortem_first",
)

METRICS_INBOX_PATH: Path = base_config.STATE_DIR / "bytefolk_metrics_inbox.json"
TUNING_STATE_PATH: Path = base_config.STATE_DIR / "bytefolk_tuning.json"
TUNING_LOG_PATH: Path = base_config.STATE_DIR / "bytefolk_tuning_log.jsonl"
TUNING_SCHEMA_PATH: Path = base_config.SCHEMAS_DIR / "bytefolk_tuning.json"

# ---------------------------------------------------------------------------
# 3. SEZIONE 4C — FIXED DESCRIPTION TEMPLATE & SOFT SUBSCRIBE (EN)
# ---------------------------------------------------------------------------
MAX_YT_DESCRIPTION_CHARS: int = 5000

FIXED_CHANNEL_IDENTITY_EN: str = (
    f"{BRAND_NAME} breaks down tech, science, data, infrastructure, probability paradoxes, "
    "engineering post-mortems, incentives, standards, and energy systems with clean visuals "
    "and plain-English baselines."
)

SOURCE_TRANSPARENCY_NOTE_EN: str = (
    "Source note: numbers, units, and dates are kept locked to the public sources cited above. "
    "If you spot a methodological quirk or dataset update, mention it in the comments."
)

SOFT_SUBSCRIBE_LINE_EN: str = (
    f"Enjoyed this breakdown? Subscribe to {BRAND_NAME} to support the channel and keep "
    "data-driven explainers coming."
)

# Hashtag base puliti (totale finale sempre limitato tra 3 e 5)
BASE_HASHTAGS_EN: tuple[str, ...] = (
    f"#{BRAND_NAME}",
    "#DataExplained",
    "#ScienceAndTech",
)

POOL_HASHTAG_MAP: dict[str, str] = {
    "core_tech": "#Technology",
    "core_science": "#Science",
    "core_data": "#Data",
    "core_infrastructure": "#Infrastructure",
    "math_probability_paradoxes": "#Probability",
    "engineering_failures_postmortems": "#Engineering",
    "economics_incentives_numbers": "#Economics",
    "history_standards_protocols": "#Standards",
    "everyday_physics_human_behavior": "#Physics",
    "environmental_energy_systems": "#Energy",
}

# Delta opzionale per Humanizer (4C + 3): zero cifre (preserva Fact Lock), zero slop, ironia asciutta.
SPOKEN_SUBSCRIBE_LINES_EN: tuple[str, ...] = (
    "If you like clean charts and skeptical footnotes, subscribing helps keep these breakdowns coming.",
    "Subscribing is optional, unlike checking the denominator, and it helps this channel grow.",
    "No alarm bell required: subscribe if you want the next baseline check in your feed.",
)
SPOKEN_SUBSCRIBE_CADENCE: int = 2  # ~1 video selezionato ogni 2 (in base a cluster_hash)
ON_SCREEN_SUBSCRIBE_NOTE_EN: str = f"Subscribe to {BRAND_NAME}"
