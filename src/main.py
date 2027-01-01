from __future__ import annotations

import os
from src.bytefolk_motion_engine import render_and_assemble_motion_video
import argparse
import json
import logging
import shutil
import sys
from pathlib import Path
from typing import Any

import jsonschema

import config
import config_bytefolk_ext as bf_ext
import config_bytefolk_ext_v2 as bf_ext2
from src.assemble_video import assemble_final_video, run_pre_upload_qa
from src.branding_watermark import apply_watermark_to_video
from src.bytefolk_cast_and_crowd import assign_visual_directives
from src.bytefolk_description import build_bytefolk_description, maybe_append_soft_subscribe_line
from src.bytefolk_humanizer import humanize_episode_preserving_facts
from src.bytefolk_topics import classify_topic_pool
from src.generate_script import build_and_validate_episode
from src.ingest_sources import enqueue_longform_topic, record_published_topic, select_candidate
from src.render_visuals import render_episode_visuals
from src.tts_and_subs import synthesize_episode_audio
from src.upload_youtube import upload_video_to_youtube

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def _build_chapter_lines(episode: dict[str, Any], segment_timings: list[dict[str, Any]]) -> list[str]:
    if episode["format"] != "long_16_9":
        return []
    seg_by_id = {s["segment_id"]: s for s in episode["narration_segments"]}
    lines: list[str] = []
    for timing in segment_timings:
        start = int(round(float(timing["start_s"])))
        mm, ss = divmod(start, 60)
        title = str(seg_by_id.get(timing["segment_id"], {}).get("chapter_title") or "Chapter").strip()
        lines.append(f"{mm:02d}:{ss:02d} {title}")
    return lines


def run_pipeline(format_name: str, *, dry_run: bool, allow_seed_fallback: bool, out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / "_work"
    work_dir.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {
        "brand_lock": bf_ext.BRAND_NAME,
        "format": format_name,
        "dry_run": dry_run,
        "allow_seed_fallback": allow_seed_fallback,
        "flags": {
            "BYTEFOLK_EXT_ENABLED": bf_ext.BYTEFOLK_EXT_ENABLED,
            "BYTEFOLK_EXT_V2_ENABLED": bf_ext2.BYTEFOLK_EXT_V2_ENABLED,
            "ENABLE_WATERMARK": bf_ext.ENABLE_WATERMARK,
            "ENABLE_HYBRID_CAST": bf_ext.ENABLE_HYBRID_CAST,
            "ENABLE_HUMANIZER": bf_ext.ENABLE_HUMANIZER,
            "ENABLE_TOPIC_EXPANSION": bf_ext.ENABLE_TOPIC_EXPANSION,
            "ENABLE_ANALYTICS_LOOP": bf_ext2.ENABLE_ANALYTICS_LOOP,
            "ENABLE_FIXED_DESCRIPTION": bf_ext2.ENABLE_FIXED_DESCRIPTION,
            "ENABLE_SPOKEN_SUBSCRIBE": bf_ext2.ENABLE_SPOKEN_SUBSCRIBE,
        },
    }

    # 1. Ingest & topic selection
    candidate = select_candidate(format_name, allow_seed_fallback=allow_seed_fallback)
    report["candidate_topic"] = candidate["topic"]
    report["is_seed_fallback"] = bool(candidate.get("is_seed_fallback", False))

    # 2. Core script generation & strict validation against schemas/episode.json
    episode = build_and_validate_episode(candidate, format_name)

    # 3. Patch 1 — Humanizer & Fact Lock
    hum_meta: dict[str, Any] | None = None
    if bf_ext.ENABLE_HUMANIZER:
        episode, hum_meta = humanize_episode_preserving_facts(
            episode, forbidden_numbers=candidate.get("forbidden_numbers")
        )
        report["bytefolk_humanizer"] = hum_meta

    # 4. Patch 2 — Soft subscribe opzionale (delta 3 + 4C)
    if bf_ext2.ENABLE_SPOKEN_SUBSCRIBE:
        episode, sub_meta = maybe_append_soft_subscribe_line(
            episode, forbidden_numbers=candidate.get("forbidden_numbers")
        )
        report["bytefolk_soft_subscribe"] = sub_meta

    # 5. Patch 1 — Topic pool + Hybrid Cast / Crowd directives
    pool_id, pool_tier = classify_topic_pool(episode["topic"], candidate.get("tokens", []))
    report["topic_pool"] = pool_id
    report["pool_tier"] = pool_tier
    if bf_ext.ENABLE_HYBRID_CAST:
        hum_schema_obj = None
        if hum_meta is not None:
            hum_schema_obj = {
                k: hum_meta[k]
                for k in ("applied", "fact_lock_passed", "fallback_reason", "callback_anchor", "pattern_interrupts", "micro_segments")
            }
        episode["bytefolk_ext"] = {
            "ext_version": "1.0",
            "brand_lock": {
                "brand_name": bf_ext.BRAND_NAME,
                "watermark_mode": "text_fallback",
                "watermark_anchor": bf_ext.WATERMARK_LOCK[format_name]["anchor"],
                "spoken_mention_used": bool((hum_meta or {}).get("spoken_mention_used", False)),
            },
            "topic_pool": pool_id,
            "pool_tier": pool_tier,
            "style_blend": bf_ext.STYLE_WEIGHTS,
            "humanizer": hum_schema_obj,
            "visual_directives": assign_visual_directives(episode),
        }

    # 6. TTS & SRT
    audio_info = synthesize_episode_audio(episode, work_dir)
    report["audio_duration_s"] = audio_info["total_duration_s"]
    report["whisper_qa"] = audio_info["whisper_qa"]

    # 7. Patch 2 — Fixed English Description Template (4C)
    episode_desc = episode["description"]
    if bf_ext2.ENABLE_FIXED_DESCRIPTION:
        chapter_lines = _build_chapter_lines(episode, audio_info["segment_timings"])
        episode_desc = build_bytefolk_description(
            hook_sentences=episode["narration_segments"][0]["text"],
            topic_pool=pool_id,
            sources=episode.get("sources", []),
            chapter_lines=chapter_lines,
            extra_tags=episode.get("tags", []),
        )
        episode["description"] = episode_desc
        report["bytefolk_description_applied"] = True

  # 8–9. Motion Engine 2D coerente (se attivo) oppure fallback statico v1
    motion_enabled = os.getenv("BYTEFOLK_MOTION_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    report["flags"]["BYTEFOLK_MOTION_ENABLED"] = motion_enabled
    if motion_enabled:
        final_mp4 = render_and_assemble_motion_video(episode, audio_info, work_dir)
    else:
        rendered = render_episode_visuals(episode, work_dir)
        final_mp4 = assemble_final_video(episode, rendered, audio_info, work_dir)

    # 10. Patch 1 — Locked Watermark Overlay
    wm_mode: str | None = None
    if bf_ext.ENABLE_WATERMARK:
        final_mp4, wm_mode = apply_watermark_to_video(final_mp4, format_name)
        report["bytefolk_watermark_mode"] = wm_mode
        if episode.get("bytefolk_ext") is not None:
            episode["bytefolk_ext"]["brand_lock"]["watermark_mode"] = wm_mode

    # 11. Validazione finale dello schema esteso se popolato
    if episode.get("bytefolk_ext") is not None:
        ext_schema = json.loads(bf_ext.EXT_SCHEMA_PATH.read_text(encoding="utf-8"))
        jsonschema.validate(instance=episode["bytefolk_ext"], schema=ext_schema)

    # 12. Pre-upload QA & salvataggio artefatti puliti
    qa = run_pre_upload_qa(final_mp4, episode, audio_info)
    report["qa"] = qa

    artifact_mp4 = out_dir / "final.mp4"
    shutil.copy2(final_mp4, artifact_mp4)
    shutil.copy2(audio_info["srt_path"], out_dir / "captions.srt")
    (out_dir / "description.txt").write_text(episode_desc, encoding="utf-8")
    (out_dir / "episode.json").write_text(json.dumps(episode, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # 13. Upload YouTube & aggiornamento state/ (solo se NON dry_run)
    if dry_run:
        report["upload"] = {"skipped": True, "reason": "dry_run"}
        logger.info("[DRY RUN] Artifacts written to %s", out_dir)
    else:
        upload_res = upload_video_to_youtube(
            artifact_mp4, episode, description_override=episode_desc, srt_path=out_dir / "captions.srt"
        )
        report["upload"] = upload_res
        record_published_topic(
            episode=episode,
            tokens=candidate.get("tokens", []),
            video_id=upload_res["video_id"],
            topic_pool=pool_id,
        )
        if format_name == "short_9_16" and episode.get("is_teaser_for_longform"):
            enqueue_longform_topic(candidate)
        logger.info("[UPLOADED] %s (%s)", upload_res["url"], upload_res["privacy_actual"])

    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Bytefolk Zero-Touch YouTube Pipeline")
    parser.add_argument("--format", required=True, choices=["short_9_16", "long_16_9"])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-seed-fallback", action="store_true")
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args()

    out_dir = args.out_dir or (config.BUILD_DIR / ("short_run" if args.format == "short_9_16" else "long_run"))
    return run_pipeline(
        args.format,
        dry_run=args.dry_run,
        allow_seed_fallback=args.allow_seed_fallback,
        out_dir=out_dir,
    )


if __name__ == "__main__":
    sys.exit(main())
