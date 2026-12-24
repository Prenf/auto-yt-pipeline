from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import config
from src.assemble_video import assemble_final_video
from src.generate_script import build_and_validate_episode
from src.ingest_sources import (
    commit_episode_to_state,
    load_longform_queue,
    load_seen_topics,
    save_longform_queue,
    save_seen_topics,
    select_episode_candidate,
)
from src.render_visuals import render_episode_visuals
from src.tts_and_subs import synthesize_audio_and_subtitles
from src.upload_youtube import upload_video_to_youtube

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("main")


def _inject_chapters_into_description(episode: dict[str, Any], chapters: list[dict[str, str]]) -> None:
    episode["seo"]["chapters"] = chapters
    if episode["format"] != "long_16_9" or len(chapters) < 3:
        return
    chapter_block = "Chapters:\n" + "\n".join(f"{c['timestamp']} {c['title']}" for c in chapters)
    desc = episode["seo"]["description"]
    if "Chapters:\n" not in desc:
        marker = "Sources referenced:"
        if marker in desc:
            episode["seo"]["description"] = desc.replace(marker, f"{chapter_block}\n\n{marker}", 1)
        else:
            episode["seo"]["description"] = f"{chapter_block}\n\n{desc}"
    if episode["locales"]["en"]["enabled"]:
        episode["locales"]["en"]["translated_description"] = episode["seo"]["description"]


def _parse_fps(rate_str: str) -> float:
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        return float(num) / max(1.0, float(den))
    return float(rate_str)


def run_pre_upload_qa(
    video_path: Path,
    srt_path: Path,
    profile: config.VideoProfile,
) -> dict[str, Any]:
    errors: list[str] = []
    if not video_path.exists() or video_path.stat().st_size < 100_000:
        return {"passed": False, "errors": ["Final MP4 missing or smaller than 100KB."]}

    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(video_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    meta = json.loads(probe.stdout)
    streams = meta.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(meta.get("format", {}).get("duration", 0.0))

    if v_stream is None:
        errors.append("Missing video stream.")
    if a_stream is None:
        errors.append("Missing audio stream.")

    width = int(v_stream.get("width", 0)) if v_stream else 0
    height = int(v_stream.get("height", 0)) if v_stream else 0
    fps = _parse_fps(str(v_stream.get("r_frame_rate", "0/1"))) if v_stream else 0.0

    if (width, height) != (profile.width, profile.height):
        errors.append(f"Unexpected resolution {width}x{height} (expected {profile.width}x{profile.height}).")
    if abs(fps - profile.fps) > 1.0:
        errors.append(f"Unexpected FPS {fps:.2f} (expected {profile.fps}).")
    if not (profile.min_duration_s <= duration <= profile.max_duration_s):
        errors.append(
            f"Duration {duration:.1f}s outside allowed [{profile.min_duration_s}, {profile.max_duration_s}]s."
        )

    # Check audio is neither silent nor severely dead via FFmpeg volumedetect.
    vol = subprocess.run(
        ["ffmpeg", "-i", str(video_path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    mean_match = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", vol.stderr)
    max_match = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", vol.stderr)
    mean_db = float(mean_match.group(1)) if mean_match else -99.0
    max_db = float(max_match.group(1)) if max_match else -99.0
    if mean_db < -42.0 or max_db < -20.0:
        errors.append(f"Audio appears mute/too quiet (mean={mean_db} dB, max={max_db} dB).")

    # Verify non-empty SRT subtitles.
    if not srt_path.exists() or srt_path.stat().st_size < 40:
        errors.append("Subtitle SRT file is missing or empty.")
    else:
        srt_text = srt_path.read_text(encoding="utf-8")
        cue_arrows = srt_text.count("-->")
        if cue_arrows < 2:
            errors.append(f"Subtitle SRT has too few cues ({cue_arrows}).")
    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "metrics": {
            "size_bytes": video_path.stat().st_size,
            "width": width,
            "height": height,
            "fps": round(fps, 2),
            "duration_s": round(duration, 2),
            "mean_volume_db": mean_db,
            "max_volume_db": max_db,
        },
    }


def _write_report(report: dict[str, Any]) -> None:
    report_path = config.BUILD_DIR / "latest_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-touch YouTube automation pipeline")
    parser.add_argument("--mode", required=True, choices=["short", "long"], help="Target format mode")
    parser.add_argument("--dry-run", action="store_true", help="Render & QA without upload or state commit")
    parser.add_argument(
        "--allow-seed-fallback",
        action="store_true",
        help="Allow verified notebook offline seed if live feeds return no numeric clusters",
    )
    args = parser.parse_args()

    config.ensure_runtime_dirs()
    format_name = "short_9_16" if args.mode == "short" else "long_16_9"
    profile = config.VIDEO_PROFILES[format_name]
    report: dict[str, Any] = {
        "mode": args.mode,
        "format": format_name,
        "locale": config.ACTIVE_LOCALE,
        "dry_run": args.dry_run,
        "privacy_status": config.YT_PRIVACY_STATUS,
        "status": "started",
    }

    try:
        logger.info("Step 1/6: Loading state & ingesting public sources...")
        seen_state = load_seen_topics()
        queue_state = load_longform_queue()
        candidate, pending_queue, queue_changed, reason = select_episode_candidate(
            mode=args.mode,
            seen_state=seen_state,
            queue_state=queue_state,
            allow_seed_fallback=args.allow_seed_fallback,
        )
        report["selection_reason"] = reason
        if candidate is None:
            logger.info("No eligible topic found (%s). Skipping safely with exit 0.", reason)
            report["status"] = "skipped_no_topic"
            _write_report(report)
            return 0

        logger.info("Step 2/6: Generating & linting English episode for '%s'...", candidate["topic"])
        episode = build_and_validate_episode(candidate, format_name)
        work_dir = config.BUILD_DIR / episode["episode_id"]
        work_dir.mkdir(parents=True, exist_ok=True)
        report["episode_id"] = episode["episode_id"]
        report["topic"] = episode["topic"]
        report["cluster_hash"] = episode["cluster_hash"]
        report["is_teaser_for_longform"] = episode.get("is_teaser_for_longform", False)

        logger.info("Step 3/6: Synthesizing English TTS, loudness norm, and Whisper timestamps...")
        audio_bundle = synthesize_audio_and_subtitles(episode, work_dir)
        _inject_chapters_into_description(episode, audio_bundle["chapters"])
        (work_dir / "episode.json").write_text(
            json.dumps(episode, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        report["audio"] = {
            "total_duration": round(audio_bundle["total_duration"], 2),
            "whisper_language": audio_bundle["whisper_language"],
            "whisper_language_prob": audio_bundle["whisper_language_prob"],
            "subtitle_cues": audio_bundle["cue_count"],
        }

        logger.info("Step 4/6: Rendering charts, HTML/CSS cards, and fallback plates...")
        visuals = render_episode_visuals(episode, work_dir)

        logger.info("Step 5/6: Assembling video with FFmpeg (Ken Burns + ducking + ASS subtitles)...")
        final_mp4 = assemble_final_video(episode, audio_bundle, visuals, work_dir)

        logger.info("Running pre-upload QA checks...")
        qa = run_pre_upload_qa(final_mp4, audio_bundle["srt_path"], profile)
        report["qa"] = qa
        if not qa["passed"]:
            raise RuntimeError("Pre-upload QA failed:\n- " + "\n- ".join(qa["errors"]))
        logger.info("QA passed: %s", qa["metrics"])

        if args.dry_run:
            logger.info("Dry-run complete! Skipping YouTube upload and state persistence.")
            report["status"] = "dry_run_success"
            _write_report(report)
            return 0

        logger.info("Step 6/6: Uploading to YouTube Data API v3...")
        thumb_path = work_dir / "thumbnail_16_9.png"
        upload_res = upload_video_to_youtube(
            episode=episode,
            video_path=final_mp4,
            srt_path=audio_bundle["srt_path"],
            thumbnail_path=thumb_path if thumb_path.exists() else None,
        )
        report["upload"] = upload_res

        # Persist state strictly AFTER successful upload confirmation.
        updated_seen, updated_queue = commit_episode_to_state(
            episode=episode,
            candidate=candidate,
            seen_state=seen_state,
            queue_state=pending_queue,
            youtube_video_id=upload_res["video_id"],
        )
        save_seen_topics(updated_seen)
        save_longform_queue(updated_queue)
        report["queue_reserved_new"] = queue_changed
        report["status"] = "uploaded_success"
        _write_report(report)
        logger.info("Pipeline finished successfully: %s", upload_res["url"])
        return 0

    except Exception as exc:
        logger.exception("Pipeline failed: %s", exc)
        report["status"] = "failed"
        report["error"] = str(exc)
        _write_report(report)
        return 1


if __name__ == "__main__":
    sys.exit(main())
