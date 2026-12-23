from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
SCHEMAS_DIR = BASE_DIR / "schemas"
STATE_DIR = BASE_DIR / "state"
ASSETS_DIR = BASE_DIR / "assets"
STOCK_CLIPS_DIR = ASSETS_DIR / "stock_clips"
BUILD_DIR = BASE_DIR / "build"

EPISODE_SCHEMA_PATH = SCHEMAS_DIR / "episode.json"
SEEN_TOPICS_PATH = STATE_DIR / "seen_topics.json"
LONGFORM_QUEUE_PATH = STATE_DIR / "longform_queue.json"


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class VideoProfile:
    format_name: str
    width: int
    height: int
    fps: int
    min_duration_s: float
    max_duration_s: float
    pause_between_segments_s: float
    min_words: int
    max_words: int
    safe_top_px: int
    safe_bottom_px: int
    safe_side_px: int
    subtitle_font_size: int
    subtitle_margin_v: int


VIDEO_PROFILES: dict[str, VideoProfile] = {
    "short_9_16": VideoProfile(
        format_name="short_9_16",
        width=1080,
        height=1920,
        fps=30,
        min_duration_s=22.0,
        max_duration_s=58.5,
        pause_between_segments_s=0.22,
        min_words=60,
        max_words=150,
        safe_top_px=180,
        safe_bottom_px=470,
        safe_side_px=76,
        subtitle_font_size=54,
        subtitle_margin_v=360,
    ),
    "long_16_9": VideoProfile(
        format_name="long_16_9",
        width=1920,
        height=1080,
        fps=30,
        min_duration_s=110.0,
        max_duration_s=480.0,
        pause_between_segments_s=0.38,
        min_words=280,
        max_words=900,
        safe_top_px=70,
        safe_bottom_px=150,
        safe_side_px=96,
        subtitle_font_size=42,
        subtitle_margin_v=62,
    ),
}

# Multi-channel readiness: only "en" is enabled for v1.
# Voices are edge-tts assumptions; confirm available names via `edge-tts --list-voices`.
LOCALES_CONFIG: dict[str, dict[str, Any]] = {
    "en": {
        "enabled": True,
        "status": "active",
        "voice": os.getenv("TTS_VOICE_EN", "en-US-AndrewNeural"),
        "fallback_voice": "en-US-AriaNeural",
        "speech_rate": "+4%",
        "whisper_lang": "en",
        "youtube_channel_env_prefix": "YT_",
        "synthetic_disclosure": (
            "Production note: This episode uses automated data-to-script formatting, "
            "generated charts/visual cards, and synthetic neural narration (TTS) based "
            "solely on the public sources cited above."
        ),
    },
    "es": {
        "enabled": False,
        "status": "reserved",
        "voice": "es-ES-AlvaroNeural",
        "fallback_voice": "es-MX-DaliaNeural",
        "speech_rate": "+0%",
        "whisper_lang": "es",
        "youtube_channel_env_prefix": "YT_ES_",
        "synthetic_disclosure": "",
    },
    "de": {
        "enabled": False,
        "status": "reserved",
        "voice": "de-DE-ConradNeural",
        "fallback_voice": "de-DE-KatjaNeural",
        "speech_rate": "+0%",
        "whisper_lang": "de",
        "youtube_channel_env_prefix": "YT_DE_",
        "synthetic_disclosure": "",
    },
    "fr": {
        "enabled": False,
        "status": "reserved",
        "voice": "fr-FR-HenriNeural",
        "fallback_voice": "fr-FR-DeniseNeural",
        "speech_rate": "+0%",
        "whisper_lang": "fr",
        "youtube_channel_env_prefix": "YT_FR_",
        "synthetic_disclosure": "",
    },
    "ja": {
        "enabled": False,
        "status": "reserved",
        "voice": "ja-JP-KeitaNeural",
        "fallback_voice": "ja-JP-NanamiNeural",
        "speech_rate": "+0%",
        "whisper_lang": "ja",
        "youtube_channel_env_prefix": "YT_JA_",
        "synthetic_disclosure": "",
    },
    "it": {
        "enabled": False,
        "status": "reserved",
        "voice": "it-IT-DiegoNeural",
        "fallback_voice": "it-IT-ElsaNeural",
        "speech_rate": "+0%",
        "whisper_lang": "it",
        "youtube_channel_env_prefix": "YT_IT_",
        "synthetic_disclosure": "",
    },
}

ACTIVE_LOCALE = os.getenv("ACTIVE_LOCALE", "en").strip().lower()
if ACTIVE_LOCALE not in LOCALES_CONFIG:
    raise ValueError(f"Unsupported ACTIVE_LOCALE: {ACTIVE_LOCALE!r}")
if not LOCALES_CONFIG[ACTIVE_LOCALE]["enabled"]:
    raise ValueError(
        f"Locale {ACTIVE_LOCALE!r} is reserved/disabled in v1. "
        "Enable it in config.py only after configuring its dedicated YouTube secrets."
    )

# YouTube secrets & safe rollout defaults (never hardcode credentials)
ALLOWED_PRIVACY = {"unlisted", "private", "public"}
_raw_privacy = os.getenv("YT_PRIVACY_STATUS", "unlisted").strip().lower()
YT_PRIVACY_STATUS = _raw_privacy if _raw_privacy in ALLOWED_PRIVACY else "unlisted"

YT_CLIENT_ID = os.getenv("YT_CLIENT_ID", "").strip()
YT_CLIENT_SECRET = os.getenv("YT_CLIENT_SECRET", "").strip()
YT_REFRESH_TOKEN = os.getenv("YT_REFRESH_TOKEN", "").strip()
YT_MADE_FOR_KIDS = _parse_bool_env("YT_MADE_FOR_KIDS", False)
# Assumption to verify against YouTube Data API v3 `videos.insert` REST reference:
YT_DECLARE_SYNTHETIC_MEDIA = _parse_bool_env("YT_DECLARE_SYNTHETIC_MEDIA", False)
YT_UPLOAD_CAPTIONS = _parse_bool_env("YT_UPLOAD_CAPTIONS", False)
# Assumption: category 28 = Science & Technology (verify via `videoCategories.list`).
YT_CATEGORY_ID = os.getenv("YT_CATEGORY_ID", "28").strip() or "28"

# Transcription model configuration (`faster-whisper` runs on CPU INT8 on GitHub runners)
WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "base.en").strip() or "base.en"
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8").strip() or "int8"

# Anti-duplication and cross-format embargo settings
SHORT_COOLDOWN_DAYS = int(os.getenv("SHORT_COOLDOWN_DAYS", "30"))
LONGFORM_COOLDOWN_DAYS = int(os.getenv("LONGFORM_COOLDOWN_DAYS", "60"))
LONGFORM_EMBARGO_DAYS = int(os.getenv("LONGFORM_EMBARGO_DAYS", "14"))
CLUSTER_SIMILARITY_THRESHOLD = float(os.getenv("CLUSTER_SIMILARITY_THRESHOLD", "0.45"))
LONGFORM_MIN_FACTS = 3
LONGFORM_MIN_SOURCES = 2
MAX_NGRAM_COPY_OVERLAP = 0.25

# Cohesive Tech / Science / Data dark palette
THEME: dict[str, str] = {
    "bg": "#0B1220",
    "surface": "#131E33",
    "surface_alt": "#1A2942",
    "border": "#263959",
    "accent": "#38BDF8",
    "accent_2": "#34D399",
    "warning": "#F59E0B",
    "text": "#F1F5F9",
    "muted": "#94A3B8",
}

DEFAULT_SOURCE_FEEDS: list[dict[str, str]] = [
    {
        "name": "Our World in Data",
        # ASSUMPTION: exact Atom/RSS endpoint is not shown in the notebook snapshot;
        # verify with `curl -I` or override via SOURCE_FEEDS_JSON secret.
        "url": "https://ourworldindata.org/atom.xml",
        "fallback_page_url": "https://ourworldindata.org/",
        "domain_hint": "data",
    },
    {
        "name": "European Space Agency",
        # ASSUMPTION: exact RSS endpoint is not shown in the notebook snapshot;
        # verify with `curl -I` or override via SOURCE_FEEDS_JSON secret.
        "url": "https://www.esa.int/rssfeed/Our_Activities/Space_News",
        "fallback_page_url": "https://www.esa.int/",
        "domain_hint": "science",
    },
]


def load_source_feeds() -> list[dict[str, str]]:
    raw = os.getenv("SOURCE_FEEDS_JSON", "").strip()
    if not raw:
        return list(DEFAULT_SOURCE_FEEDS)
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise ValueError("SOURCE_FEEDS_JSON must be a JSON array of feed objects.")
    cleaned: list[dict[str, str]] = []
    for item in parsed:
        if isinstance(item, dict) and item.get("name") and item.get("url"):
            cleaned.append(
                {
                    "name": str(item["name"]).strip(),
                    "url": str(item["url"]).strip(),
                    "fallback_page_url": str(item.get("fallback_page_url", "")).strip(),
                    "domain_hint": str(item.get("domain_hint", "tech")).strip(),
                }
            )
    return cleaned or list(DEFAULT_SOURCE_FEEDS)


def get_locale_secrets(locale: str) -> tuple[str, str, str]:
    prefix = LOCALES_CONFIG[locale]["youtube_channel_env_prefix"]
    return (
        os.getenv(f"{prefix}CLIENT_ID", "").strip(),
        os.getenv(f"{prefix}CLIENT_SECRET", "").strip(),
        os.getenv(f"{prefix}REFRESH_TOKEN", "").strip(),
    )


def ensure_runtime_dirs() -> None:
    for path in (STATE_DIR, BUILD_DIR, STOCK_CLIPS_DIR):
        path.mkdir(parents=True, exist_ok=True)
