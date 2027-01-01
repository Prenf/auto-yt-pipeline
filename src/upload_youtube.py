from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

import config

logger = logging.getLogger(__name__)


def _clamp_tags(tags: list[str], max_total_chars: int = 460) -> list[str]:
    clean: list[str] = []
    used = 0
    seen: set[str] = set()
    for raw in tags:
        t = str(raw).strip().lstrip("#")
        if not t or t.lower() in seen:
            continue
        cost = len(t) + (1 if clean else 0)
        if used + cost > max_total_chars:
            break
        clean.append(t)
        seen.add(t.lower())
        used += cost
        if len(clean) >= 15:
            break
    return clean


def upload_video_to_youtube(
    video_path: Path,
    episode: dict[str, Any],
    *,
    description_override: str | None = None,
    srt_path: Path | None = None,
) -> dict[str, Any]:
    cid = os.getenv("YT_CLIENT_ID", "").strip()
    csec = os.getenv("YT_CLIENT_SECRET", "").strip()
    rtok = os.getenv("YT_REFRESH_TOKEN", "").strip()
    if not (cid and csec and rtok):
        raise RuntimeError("Missing YouTube OAuth secrets (YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN).")

    privacy = os.getenv("YT_PRIVACY_STATUS", config.YT_PRIVACY_STATUS).strip().lower()
    if privacy not in {"private", "unlisted", "public"}:
        privacy = "unlisted"

    creds = Credentials(
        token=None,
        refresh_token=rtok,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=cid,
        client_secret=csec,
    )
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)

    description = (description_override if description_override is not None else episode["description"])[:5000]
    body = {
        "snippet": {
            "title": str(episode["title"])[:100],
            "description": description,
            "tags": _clamp_tags(episode.get("tags", [])),
            "categoryId": config.YT_CATEGORY_ID,
            "defaultLanguage": config.CHANNEL_LANGUAGE,
            "defaultAudioLanguage": config.CHANNEL_LANGUAGE,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=-1, resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        _, response = req.next_chunk()

    video_id = str(response["id"])
    result: dict[str, Any] = {
        "video_id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "privacy_requested": privacy,
        "privacy_actual": response.get("status", {}).get("privacyStatus", privacy),
        "caption_uploaded": False,
    }

    # Sottotitoli già impressi nel video; upload traccia CC separata best-effort.
    if srt_path and srt_path.exists():
        try:
            cap_media = MediaFileUpload(str(srt_path), mimetype="application/x-subrip", resumable=False)
            youtube.captions().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "language": config.CHANNEL_LANGUAGE,
                        "name": "English",
                        "isDraft": False,
                    }
                },
                media_body=cap_media,
            ).execute()
            result["caption_uploaded"] = True
        except Exception as exc:
            logger.warning("Optional caption track upload skipped (%s); burned-in subtitles remain intact.", exc)

    return result
