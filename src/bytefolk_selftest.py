from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema

import config
import config_bytefolk_ext as ext
from src.branding_watermark import build_locked_watermark_png
from src.bytefolk_cast_and_crowd import assign_visual_directives, render_hybrid_cue_png
from src.bytefolk_humanizer import humanize_episode_preserving_facts
from src.bytefolk_topics import classify_topic_pool, rerank_candidates_balanced


def run_selftest() -> int:
    out_dir = config.BUILD_DIR / "bytefolk_selftest"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Brand & Watermark lock check
    assert ext.BRAND_NAME == "Bytefolk"
    wm_short, mode_s = build_locked_watermark_png("short_9_16", out_dir=out_dir)
    wm_long, mode_l = build_locked_watermark_png("long_16_9", out_dir=out_dir)
    print(f"[OK] Watermark 9:16 ({mode_s}): {wm_short}")
    print(f"[OK] Watermark 16:9 ({mode_l}): {wm_long}")

    # 2. Topic expansion & anti-loop re-ranking check
    sample_cands = [
        {"topic": "New AI Chip Architecture Benchmarks", "tokens": ["chip", "ai"], "sources": [{}], "facts": [{}]},
        {"topic": "Simpson's Paradox in University Data", "tokens": ["paradox", "simpson"], "sources": [{}], "facts": [{}, {}]},
        {"topic": "How UTC Standard Replaced Local Rail Time", "tokens": ["standard", "utc"], "sources": [{}], "facts": [{}]},
    ]
    fake_seen = {"topics": [{"topic": "AI chip update", "tokens": ["ai", "chip"]}] * 4}
    ranked = rerank_candidates_balanced(sample_cands, fake_seen)
    pool_top, tier_top = classify_topic_pool(ranked[0]["topic"], ranked[0]["tokens"])
    print(f"[OK] Top balanced pick: {ranked[0]['topic']} -> {pool_top} ({tier_top})")

    # 3. Humanizer Fact Lock check (on minimal mock short episode)
    mock_ep = {
        "episode_id": "selftest_001",
        "format": "short_9_16",
        "cluster_hash": "a1b2c3d4e5f60718",
        "topic": "Historical Record Shift",
        "is_teaser_for_longform": False,
        "facts": [{"fact_id": "F1", "value": "80%", "unit": "%", "source_name": "Our World in Data"}],
        "narration_segments": [
            {"segment_id": "S1", "role": "hook", "chapter_title": "Hook", "text": "Why does 80% matter in this shift?", "fact_ids": ["F1"], "visual_cue_id": "C1"},
            {"segment_id": "S2", "role": "evidence", "chapter_title": "Data", "text": "According to Our World in Data, the figure moved by 80% in percent terms during the recent interval.", "fact_ids": ["F1"], "visual_cue_id": "C2"},
            {"segment_id": "S3", "role": "evidence", "chapter_title": "Context", "text": "Placed beside long-run baselines, an 80% swing changes how analysts evaluate short-term headlines across public datasets and reporting periods.", "fact_ids": ["F1"], "visual_cue_id": "C3"},
            {"segment_id": "S4", "role": "loop_cta", "chapter_title": "Takeaway", "text": "So keep checking the baseline whenever 80% defines a shift in Our World in Data reports and summaries.", "fact_ids": ["F1"], "visual_cue_id": "C4"},
        ],
        "visual_cues": [
            {"cue_id": "C1", "type": "ken_burns", "title": "Opening Shift", "payload": {}},
            {"cue_id": "C2", "type": "chart", "title": "Key Metric", "payload": {}},
            {"cue_id": "C3", "type": "html_card", "title": "Baseline Check", "payload": {}},
            {"cue_id": "C4", "type": "html_card", "title": "Takeaway", "payload": {}},
        ],
    }
    hum_ep, hum_meta = humanize_episode_preserving_facts(mock_ep)
    assert hum_meta["fact_lock_passed"], f"Fact lock failed: {hum_meta}"
    print(f"[OK] Humanizer fact lock: applied={hum_meta['applied']} reason={hum_meta['fallback_reason']}")

    # 4. Cast + Crowd + Schema validation check
    directives = assign_visual_directives(hum_ep)
    ext_payload = {
        "ext_version": "1.0",
        "brand_lock": {
            "brand_name": ext.BRAND_NAME,
            "watermark_mode": mode_s,
            "watermark_anchor": ext.WATERMARK_LOCK["short_9_16"]["anchor"],
            "spoken_mention_used": bool(hum_meta.get("spoken_mention_used", False)),
        },
        "topic_pool": pool_top,
        "pool_tier": tier_top,
        "style_blend": ext.STYLE_WEIGHTS,
        "humanizer": {k: hum_meta[k] for k in ("applied", "fact_lock_passed", "fallback_reason", "callback_anchor", "pattern_interrupts", "micro_segments")},
        "visual_directives": directives,
    }
    ext_schema = json.loads(ext.EXT_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(instance=ext_payload, schema=ext_schema)
    print("[OK] schemas/episode_bytefolk_ext.json validation passed.")

    scene_png = render_hybrid_cue_png(
        out_path=out_dir / "sample_scene_9_16.png",
        format_name="short_9_16",
        width=1080,
        height=1920,
        directive=directives[0],
        headline="Why Baselines Change Everything",
        stat="80%",
        body="Hybrid geometric + ink outline preview (comic cold-open accent).",
        source="Our World in Data",
    )
    crowd_png = render_hybrid_cue_png(
        out_path=out_dir / "sample_crowd_16_9.png",
        format_name="long_16_9",
        width=1920,
        height=1080,
        directive={"cue_id": "C_CROWD", "mode": "crowd_outlier", "cast_member": "explainer", "guest_id": None, "expression": "surprised", "hud_state": "OUTLIER CHECK", "comic_accent": False},
        headline="One Outlier Skewing the Entire Sample",
        stat="1 / 16",
        body="Same-silhouette crowd with one highlighted outlier inside safe zones.",
        source="Bytefolk selftest",
    )
    print(f"[OK] Preview PNGs created: {scene_png}, {crowd_png}")
    return 0


if __name__ == "__main__":
    sys.exit(run_selftest())
