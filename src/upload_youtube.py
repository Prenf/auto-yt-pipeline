from __future__ import annotations

import logging
import random
import time
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

import config

logger = logging.getLogger(__name__)

# Standard OAuth 2.0 constants — verify against YouTube Data API v3 authentication guide.
TOKEN_URI = "https://oauth2.googleapis.com/token"
UPLOAD_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def _build_youtube_client(locale: str):
    client_id, client_secret, refresh_token = config.get_locale_secrets(locale)
    if not (client_id and client_secret and refresh_token):
        prefix = config.LOCALES_CONFIG[locale]["youtube_channel_env_prefix"]
        raise RuntimeError(
            f"Missing YouTube OAuth secrets for locale '{locale}'. "
            f"Required env vars: {prefix}CLIENT_ID, {prefix}CLIENT_SECRET, {prefix}REFRESH_TOKEN."
        )
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=TOKEN_URI,
        client_id=client_id,
        client_secret=client_secret,
        scopes=UPLOAD_SCOPES,
    )
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _trim_tags(tags: list[str], max_total_chars: int = 440) -> list[str]:
    out: list[str] = []
    used = 0
    for tag in tags:
        clean = str(tag).strip()
        if not clean or len(clean) > 45:
            continue
        cost = len(clean) + (1 if out else 0)
        if used + cost > max_total_chars:
            break
        out.append(clean)
        used += cost
    return out


def _upload_resumable(youtube: Any, body: dict[str, Any], video_path: Path) -> str:
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                logger.info("Upload progress: %.1f%%", status.progress() * 100.0)
        except HttpError as exc:
            err_text = exc.content.decode("utf-8", errors="ignore") if getattr(exc, "content", None) else str(exc)
            if exc.resp.status == 400 and "containsSyntheticMedia" in err_text:
                raise KeyError("containsSyntheticMedia rejected by API") from exc
            if exc.resp.status == 403 and any(k in err_text for k in ("quotaExceeded", "uploadLimitExceeded")):
                raise RuntimeError(f"YouTube quota/upload limit reached (aborting safely): {err_text}") from exc
            if exc.resp.status == 401:
                raise RuntimeError("YouTube OAuth authentication failed (401). Rotate refresh token.") from exc
            if exc.resp.status in {500, 502, 503, 504} and retries < 4:
                retries += 1
                wait = (2 ** retries) + random.uniform(0.5, 1.5)
                logger.warning("Transient HTTP %s during upload; retrying in %.1fs...", exc.resp.status, wait)
                time.sleep(wait)
                continue
            raise
        except (ConnectionError, TimeoutError, OSError) as exc:
            if retries < 4:
                retries += 1
                wait = (2 ** retries) + random.uniform(0.5, 1.5)
                logger.warning("Network error (%s) during upload; retrying in %.1fs...", exc, wait)
                time.sleep(wait)
                continue
            raise

    video_id = response.get("id", "") if isinstance(response, dict) else ""
    if not video_id:
        raise RuntimeError(f"YouTube upload completed without returning a video id: {response!r}")
    return video_id


def upload_video_to_youtube(
    episode: dict[str, Any],
    video_path: Path,
    srt_path: Path | None = None,
    thumbnail_path: Path | None = None,
) -> dict[str, Any]:
    locale = config.ACTIVE_LOCALE
    youtube = _build_youtube_client(locale)

    seo = episode["seo"]
    status_body: dict[str, Any] = {
        "privacyStatus": config.YT_PRIVACY_STATUS,
        "selfDeclaredMadeForKids": config.YT_MADE_FOR_KIDS,
    }
    if config.YT_DECLARE_SYNTHETIC_MEDIA:
        status_body["containsSyntheticMedia"] = True

    body: dict[str, Any] = {
        "snippet": {
            "title": seo["title"][:100],
            "description": seo["description"][:5000],
            "tags": _trim_tags(seo.get("tags", [])),
            "categoryId": config.YT_CATEGORY_ID,
            "defaultLanguage": locale,
            "defaultAudioLanguage": locale,
        },
        "status": status_body,
    }

    logger.info("Uploading %s with privacyStatus='%s'...", video_path.name, config.YT_PRIVACY_STATUS)
    try:
        video_id = _upload_resumable(youtube, body, video_path)
    except KeyError:
        logger.warning("API rejected optional 'containsSyntheticMedia' field; retrying without it.")
        body["status"].pop("containsSyntheticMedia", None)
        video_id = _upload_resumable(youtube, body, video_path)

    logger.info("Uploaded successfully! Video ID: %s (privacy=%s)", video_id, config.YT_PRIVACY_STATUS)

    # Optional custom thumbnail for long-form (non-fatal if channel lacks custom thumbnail verification).
    if thumbnail_path and thumbnail_path.exists() and episode["format"] == "long_16_9":
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/png", resumable=False),
            ).execute()
            logger.info("Custom thumbnail uploaded for %s.", video_id)
        except HttpError as exc:
            logger.warning("Thumbnail upload skipped (non-fatal): %s", exc)

    # Optional native SRT caption upload (disabled by default to conserve quota; captions are burned in).
    if config.YT_UPLOAD_CAPTIONS and srt_path and srt_path.exists():
        try:
            youtube.captions().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "language": locale,
                        "name": f"English ({locale})",
                        "isDraft": False,
                    }
                },
                media_body=MediaFileUpload(str(srt_path), mimetype="application/octet-stream", resumable=False),
            ).execute()
            logger.info("Native SRT captions uploaded for %s.", video_id)
        except HttpError as exc:
            logger.warning("Caption upload skipped (non-fatal): %s", exc)

    return {
        "video_id": video_id,
        "privacy_status": config.YT_PRIVACY_STATUS,
        "url": f"https://www.youtube.com/watch?v={video_id}",
    }
