from __future__ import annotations

import json
import sys

import config
import config_bytefolk_ext_v2 as ext2
from src.bytefolk_analytics_loop import (
    apply_tuning_weights_to_candidates,
    default_tuning_state,
    evaluate_and_tune,
    rollback_last_tuning_step,
)
from src.bytefolk_description import build_bytefolk_description, maybe_append_soft_subscribe_line


def run_selftest() -> int:
    out_dir = config.BUILD_DIR / "bytefolk_ext_v2_selftest"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Fixed Description Template (4C)
    desc = build_bytefolk_description(
        hook_sentences="Most averages hide the one number that actually matters. Here is why baselines flip the story.",
        topic_pool="math_probability_paradoxes",
        sources=[{"name": "Our World in Data", "url": "https://ourworldindata.org/"}],
        extra_tags=["Statistics", "DataViz", "ExtraIgnoredTag"],
    )
    assert ext2.BRAND_NAME in desc
    assert ext2.SOFT_SUBSCRIBE_LINE_EN in desc
    assert len(desc) <= ext2.MAX_YT_DESCRIPTION_CHARS
    tags_line = desc.splitlines()[-1]
    tag_count = len([t for t in tags_line.split() if t.startswith("#")])
    assert 3 <= tag_count <= 5, f"Unexpected hashtag count: {tag_count}"
    (out_dir / "sample_description_en.txt").write_text(desc, encoding="utf-8")
    print(f"[OK] Description builder (hashtags={tag_count}, chars={len(desc)})")

    # 2. Optional Soft Subscribe Line + Fact Lock (delta 3 + 4C)
    mock_long = {
        "episode_id": "v2_test_01",
        "format": "long_16_9",
        "cluster_hash": "02a1b2c3d4e5f607",  # even -> triggers cadence
        "is_teaser_for_longform": False,
        "facts": [{"fact_id": "F1", "value": "42%", "unit": "%", "source_name": "Our World in Data"}],
        "narration_segments": [
            {"segment_id": "S1", "role": "hook", "chapter_title": "Hook", "text": "Wait: 42% sounds huge until you inspect the denominator.", "fact_ids": ["F1"], "visual_cue_id": "C1"},
            {"segment_id": "S2", "role": "evidence", "chapter_title": "Data", "text": ("Our World in Data reports 42% in percent terms across the baseline comparison series. " * 20).strip(), "fact_ids": ["F1"], "visual_cue_id": "C2"},
            {"segment_id": "S3", "role": "evidence", "chapter_title": "Context", "text": ("Comparing long-run series against noisy headlines keeps analysts grounded in the real trend. " * 24).strip(), "fact_ids": ["F1"], "visual_cue_id": "C3"},
            {"segment_id": "S4", "role": "takeaway", "chapter_title": "Takeaway", "text": "That is why checking the baseline before reacting to 42% saves time and avoids false alarms.", "fact_ids": ["F1"], "visual_cue_id": "C4"},
        ],
    }
    _, sub_meta = maybe_append_soft_subscribe_line(mock_long, enable_spoken=True)
    print(f"[OK] Soft subscribe hook: applied={sub_meta['spoken_applied']} reason={sub_meta['fallback_reason']} brand={sub_meta['brand_lock']}")

    # 3. Guardrailed Analytics Loop (4B): insufficient -> underperforming/outlier -> rollback
    base_state = default_tuning_state()
    few_records = [
        {"video_id": f"v{i}", "format": "short_9_16", "window": "72h", "topic_pool": "core_tech", "views": 1000}
        for i in range(4)
    ]
    _, dec_few = evaluate_and_tune(few_records, base_state, dry_run=True)
    assert all(d["classification"] == "insufficient_baseline" for d in dec_few)
    print("[OK] Guardrail: insufficient_baseline enforced when samples < 5.")

    rich_records = [
        {"video_id": f"b{i}", "format": "short_9_16", "window": "72h", "topic_pool": "core_tech", "views": 1000, "early_retention_pct": 60, "ctr_pct": 5.0, "watch_time_ratio": 0.7}
        for i in range(6)
    ] + [
        {"video_id": "out_1", "format": "short_9_16", "window": "72h", "topic_pool": "math_probability_paradoxes", "views": 2200, "early_retention_pct": 85, "ctr_pct": 8.2, "watch_time_ratio": 0.98, "hook_type": "paradox_open"},
    ]
    tuned_state, dec_rich = evaluate_and_tune(rich_records, base_state, dry_run=False)
    out_dec = [d for d in dec_rich if d["video_id"] == "out_1"][0]
    assert out_dec["classification"] == "outlier", f"Expected outlier, got {out_dec}"
    restored, ok_rb = rollback_last_tuning_step(tuned_state)
    assert ok_rb and restored["pool_weights"]["math_probability_paradoxes"] == 1.0
    (out_dir / "sample_analytics_decisions.json").write_text(json.dumps(dec_rich, indent=2), encoding="utf-8")
    print(f"[OK] Analytics loop outlier={out_dec['composite_score']} + rollback verified.")

    # 4. Wrapper anti-loop + tuning weights
    cands = [
        {"topic": "Legacy protocol RFC history", "tokens": ["protocol", "rfc"], "sources": [{}], "facts": [{}]},
        {"topic": "Simpson paradox in admission rates", "tokens": ["paradox", "simpson"], "sources": [{}], "facts": [{}]},
    ]
    ranked = apply_tuning_weights_to_candidates(cands, {"topics": []}, tuning_state=tuned_state)
    print(f"[OK] Weighted rerank top pick: {ranked[0]['topic']}")
    return 0


if __name__ == "__main__":
    sys.exit(run_selftest())
