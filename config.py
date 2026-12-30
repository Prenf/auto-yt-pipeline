from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR: Path = Path(__file__).resolve().parent
ASSETS_DIR: Path = BASE_DIR / "assets"
SCHEMAS_DIR: Path = BASE_DIR / "schemas"
STATE_DIR: Path = BASE_DIR / "state"
BUILD_DIR: Path = BASE_DIR / "build"
STOCK_CLIPS_DIR: Path = ASSETS_DIR / "stock_clips"

SEEN_TOPICS_PATH: Path = STATE_DIR / "seen_topics.json"
LONGFORM_QUEUE_PATH: Path = STATE_DIR / "longform_queue.json"
EPISODE_SCHEMA_PATH: Path = SCHEMAS_DIR / "episode.json"

CHANNEL_LANGUAGE: str = "en"
RESERVED_LOCALES: tuple[str, ...] = ("es", "de", "fr", "ja", "it")


@dataclass(frozen=True)
class VideoProfile:
    format_name: str
    width: int
    height: int
    fps: int
    min_words: int
    max_words: int
    min_duration_s: float
    max_duration_s: float
    voice: str
    rate: str
    pitch: str


DEFAULT_TTS_VOICE: str = os.getenv("TTS_VOICE", "en-GB-SoniaNeural").strip() or "en-GB-SoniaNeural"

VIDEO_PROFILES: dict[str, VideoProfile] = {
    "short_9_16": VideoProfile(
        format_name="short_9_16",
        width=1080,
        height=1920,
        fps=30,
        min_words=55,
        max_words=150,
        min_duration_s=18.0,
        max_duration_s=58.0,
        voice=DEFAULT_TTS_VOICE,
        rate=os.getenv("TTS_RATE_SHORT", "+4%").strip() or "+4%",
        pitch=os.getenv("TTS_PITCH_SHORT", "+0Hz").strip() or "+0Hz",
    ),
    "long_16_9": VideoProfile(
        format_name="long_16_9",
        width=1920,
        height=1080,
        fps=30,
        min_words=500,
        max_words=2200,
        min_duration_s=150.0,
        max_duration_s=720.0,
        voice=DEFAULT_TTS_VOICE,
        rate=os.getenv("TTS_RATE_LONG", "+0%").strip() or "+0%",
        pitch=os.getenv("TTS_PITCH_LONG", "+0Hz").strip() or "+0Hz",
    ),
}

# Cooldown anti-duplicazione cross-formato (giorni)
SAME_TOPIC_COOLDOWN_DAYS: int = 30
TEASER_EMBARGO_DAYS: int = 7

# Impostazioni Upload YouTube
YT_CATEGORY_ID: str = os.getenv("YT_CATEGORY_ID", "28").strip() or "28"  # Science & Technology
YT_PRIVACY_STATUS: str = os.getenv("YT_PRIVACY_STATUS", "unlisted").strip().lower() or "unlisted"
if YT_PRIVACY_STATUS not in {"private", "unlisted", "public"}:
    YT_PRIVACY_STATUS = "unlisted"

# QA / Audio
AUDIO_SAMPLE_RATE: int = 48000
TARGET_LUFS: float = -16.0
ENABLE_WHISPER_QA: bool = os.getenv("ENABLE_WHISPER_QA", "false").strip().lower() in {"1", "true", "yes", "on"}
