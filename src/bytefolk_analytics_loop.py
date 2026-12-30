from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jsonschema

import config
import config_bytefolk_ext as ext1
import config_bytefolk_ext_v2 as ext2
from src.bytefolk_topics import TOPIC_POOLS, rerank_candidates_balanced

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _clamp(value: float, low: float, high: float) -> float:
    return round(max(low, min(high, value)), 4)


def default_tuning_state() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "brand_lock": ext2.BRAND_NAME,
        "updated_at_utc": None,
        "pool_weights": {pool_id: 1.0 for pool_id in TOPIC_POOLS},
        "adjacent_pool_max_ratio": float(ext1.ADJACENT_POOL_MAX_RATIO),
        "format_policies": {
            "short_9_16": {
                "preferred_hook_frame": "contrast_stat",
                "pacing_target_multiplier": 1.0,
                "cooldown_until_utc": None,
                "last_tuned_at_utc": None,
            },
            "long_16_9": {
                "preferred_hook_frame": "paradox_open",
                "pacing_target_multiplier": 1.0,
                "cooldown_until_utc": None,
                "last_tuned_at_utc": None,
            },
        },
        "evaluations": [],
        "last_applied_snapshot": None,
    }


def validate_tuning_state(state: dict[str, Any]) -> None:
    schema = json.loads(ext2.TUNING_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(instance=state, schema=schema)


def load_tuning_state(path: Path | None = None) -> dict[str, Any]:
    target = path or ext2.TUNING_STATE_PATH
    if not target.exists():
        return default_tuning_state()
    data = json.loads(target.read_text(encoding="utf-8"))
    validate_tuning_state(data)
    return data


def save_tuning_state(state: dict[str, Any], path: Path | None = None) -> None:
    validate_tuning_state(state)
    target = path or ext2.TUNING_STATE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def append_decision_log(entry: dict[str, Any], path: Path | None = None) -> None:
    target = path or ext2.TUNING_LOG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def compute_rolling_baseline(
    records: list[dict[str, Any]],
    format_name: str,
    window: str,
    *,
    exclude_video_id: str | None = None,
    max_samples: int = 30,
) -> dict[str, Any]:
    """Calcola mediane mobili per formato e finestra (zero soglie assolute hardcodate)."""
    peers = [
        r for r in records
        if r.get("format") == format_name
        and r.get("window") == window
        and (exclude_video_id is None or r.get("video_id") != exclude_video_id)
    ]
    peers = peers[-max_samples:]
    medians: dict[str, float | None] = {}
    for metric in ext2.SIGNAL_WEIGHTS:
        vals = [
            float(r[metric]) for r in peers
            if isinstance(r.get(metric), (int, float)) and r[metric] is not None
        ]
        medians[metric] = float(statistics.median(vals)) if vals else None
    return {"sample_count": len(peers), "medians": medians}


def classify_video_window(
    record: dict[str, Any],
    baseline: dict[str, Any],
) -> tuple[str, float | None, dict[str, float]]:
    sample_count = int(baseline.get("sample_count", 0))
    if sample_count < ext2.MIN_BASELINE_SAMPLES:
        return "insufficient_baseline", None, {}

    medians = baseline.get("medians", {})
    ratios: dict[str, float] = {}
    weighted_sum = 0.0
    total_weight = 0.0

    for metric, weight in ext2.SIGNAL_WEIGHTS.items():
        val = record.get(metric)
        med = medians.get(metric)
        if not isinstance(val, (int, float)) or not isinstance(med, (int, float)) or med <= 0:
            continue
        ratio = float(val) / float(med)
        ratios[metric] = round(ratio, 4)
        weighted_sum += ratio * weight
        total_weight += weight

    if total_weight <= 0.0:
        return "insufficient_baseline", None, {}

    composite = round(weighted_sum / total_weight, 4)
    if composite <= ext2.UNDERPERFORM_RATIO:
        return "underperforming", composite, ratios
    if composite >= ext2.OUTLIER_RATIO:
        return "outlier", composite, ratios
    return "baseline", composite, ratios


def extract_outlier_traits(record: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    fmt = str(record.get("format", "short_9_16"))
    pool = str(record.get("topic_pool") or "core_data")
    traits = {
        "hook_type": str(record.get("hook_type") or "unknown"),
        "metaphor_density": record.get("metaphor_density"),
        "hud_crowd_pattern": str(record.get("hud_crowd_pattern") or "character_hud"),
        "topic_pool": pool,
        "format": fmt,
    }
    proposals: list[dict[str, str]] = []
    if fmt == "short_9_16":
        proposals.append({
            "type": "longform_expansion",
            "topic_pool": pool,
            "reason": "short_outlier_signal",
            "note": f"Evaluate a deeper 16:9 follow-up on pool '{pool}' respecting cross-format cooldown.",
        })
    else:
        proposals.append({
            "type": "bounded_followup",
            "topic_pool": pool,
            "reason": "longform_outlier_signal",
            "note": f"Propose one adjacent angle on pool '{pool}' using the winning hook framing.",
        })
    return traits, proposals


def _next_hook_frame(current: str) -> str:
    frames = ext2.ALLOWED_HOOK_FRAMES
    if current not in frames:
        return frames[0]
    return frames[(frames.index(current) + 1) % len(frames)]


def _cooldown_active(last_tuned_iso: str | None, now: datetime) -> bool:
    last_dt = _parse_iso(last_tuned_iso)
    if last_dt is None:
        return False
    return (now - last_dt) < timedelta(hours=ext2.TUNING_COOLDOWN_HOURS)


def evaluate_and_tune(
    metrics_records: list[dict[str, Any]],
    state: dict[str, Any],
    *,
    dry_run: bool = True,
    now_utc: datetime | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    Valuta record di metriche rispetto alle baseline mobili e applica solo aggiustamenti
    bounded, clampati, reversibili e con cooldown (mai toccando fatti o watermark Bytefolk).
    """
    now = now_utc or _utc_now()
    next_state = copy.deepcopy(state)
    decisions: list[dict[str, Any]] = []

    already_seen = {
        (ev.get("video_id"), ev.get("window"))
        for ev in next_state.get("evaluations", [])
    }

    snapshot_taken = False
    for record in metrics_records:
        vid = str(record.get("video_id") or "").strip()
        fmt = str(record.get("format") or "")
        window = str(record.get("window") or "72h")
        if not vid or fmt not in {"short_9_16", "long_16_9"} or window not in ext2.ANALYTICS_WINDOWS_HOURS:
            continue
        if (vid, window) in already_seen:
            continue

        baseline = compute_rolling_baseline(metrics_records, fmt, window, exclude_video_id=vid)
        label, composite, ratios = classify_video_window(record, baseline)
        pool_id = str(record.get("topic_pool") or "core_data")
        if pool_id not in next_state["pool_weights"]:
            pool_id = "core_data"

        adjustments: list[dict[str, Any]] = []
        outlier_traits: dict[str, Any] | None = None
        followup_proposals: list[dict[str, str]] = []
        policy = next_state["format_policies"][fmt]

        if label in {"underperforming", "outlier"} and not _cooldown_active(policy.get("last_tuned_at_utc"), now):
            if not snapshot_taken:
                snap = copy.deepcopy(next_state)
                snap["last_applied_snapshot"] = None
                next_state["last_applied_snapshot"] = snap
                snapshot_taken = True

            old_w = float(next_state["pool_weights"][pool_id])
            if label == "underperforming":
                new_w = _clamp(old_w - ext2.MAX_WEIGHT_STEP, ext2.POOL_WEIGHT_MIN, ext2.POOL_WEIGHT_MAX)
                next_state["pool_weights"][pool_id] = new_w
                adjustments.append({"param": f"pool_weights.{pool_id}", "from": old_w, "to": new_w})

                old_hook = policy["preferred_hook_frame"]
                new_hook = _next_hook_frame(old_hook)
                policy["preferred_hook_frame"] = new_hook
                adjustments.append({"param": f"format_policies.{fmt}.preferred_hook_frame", "from": old_hook, "to": new_hook})

                old_pace = float(policy["pacing_target_multiplier"])
                new_pace = _clamp(old_pace - ext2.PACING_STEP, ext2.PACING_MULT_MIN, ext2.PACING_MULT_MAX)
                policy["pacing_target_multiplier"] = new_pace
                adjustments.append({"param": f"format_policies.{fmt}.pacing_target_multiplier", "from": old_pace, "to": new_pace})

                recent_same = [
                    ev for ev in next_state["evaluations"][-4:]
                    if ev.get("format") == fmt and ev.get("topic_pool") == pool_id and ev.get("classification") == "underperforming"
                ]
                if len(recent_same) + 1 >= ext2.CONSECUTIVE_UNDERPERFORM_FOR_COOLDOWN:
                    until_iso = _iso_utc(now + timedelta(days=ext2.FORMAT_COOLDOWN_DAYS))
                    policy["cooldown_until_utc"] = until_iso
                    adjustments.append({"param": f"format_policies.{fmt}.cooldown_until_utc", "to": until_iso})

            else:  # outlier
                new_w = _clamp(old_w + ext2.MAX_WEIGHT_STEP, ext2.POOL_WEIGHT_MIN, ext2.POOL_WEIGHT_MAX)
                next_state["pool_weights"][pool_id] = new_w
                adjustments.append({"param": f"pool_weights.{pool_id}", "from": old_w, "to": new_w})

                outlier_traits, followup_proposals = extract_outlier_traits(record)
                hook_type = outlier_traits["hook_type"]
                if hook_type in ext2.ALLOWED_HOOK_FRAMES:
                    old_hook = policy["preferred_hook_frame"]
                    policy["preferred_hook_frame"] = hook_type
                    if hook_type != old_hook:
                        adjustments.append({"param": f"format_policies.{fmt}.preferred_hook_frame", "from": old_hook, "to": hook_type})

            policy["last_tuned_at_utc"] = _iso_utc(now)
        elif label == "outlier":
            outlier_traits, followup_proposals = extract_outlier_traits(record)

        decision = {
            "video_id": vid,
            "format": fmt,
            "window": window,
            "topic_pool": pool_id,
            "classification": label,
            "baseline_samples": baseline["sample_count"],
            "signals_ratio": ratios,
            "composite_score": composite,
            "adjustments_applied": adjustments,
            "outlier_traits": outlier_traits,
            "followup_proposals": followup_proposals,
            "dry_run": dry_run,
            "brand_lock": ext2.BRAND_NAME,
            "evaluated_at_utc": _iso_utc(now),
        }
        decisions.append(decision)
        next_state["evaluations"].append(decision)
        already_seen.add((vid, window))

    if decisions:
        next_state["updated_at_utc"] = _iso_utc(now)
    # Limita storico valutazioni per non far crescere il JSON all'infinito
    next_state["evaluations"] = next_state["evaluations"][-200:]
    validate_tuning_state(next_state)
    return next_state, decisions


def rollback_last_tuning_step(state: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    snap = state.get("last_applied_snapshot")
    if not isinstance(snap, dict):
        return state, False
    restored = copy.deepcopy(snap)
    restored["last_applied_snapshot"] = None
    validate_tuning_state(restored)
    return restored, True


def apply_tuning_weights_to_candidates(
    candidates: list[dict[str, Any]],
    seen_state: dict[str, Any],
    tuning_state: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Wrapper puramente additivo sopra src.bytefolk_topics.rerank_candidates_balanced:
    non modifica bytefolk_topics.py e applica solo delta clampati [0.5, 1.5].
    """
    base_ranked = rerank_candidates_balanced(candidates, seen_state)
    if not base_ranked:
        return []
    t_state = tuning_state or load_tuning_state()
    weights = t_state.get("pool_weights", {})
    scored = []
    for idx, cand in enumerate(base_ranked):
        pool_id = str(cand.get("topic_pool") or "core_data")
        w = float(weights.get(pool_id, 1.0))
        # Mantiene il ranking base dominante; il peso tuning agisce come leggero nudge reversibile.
        score = (len(base_ranked) - idx) + (w - 1.0) * 3.0
        scored.append((score, -idx, cand))
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [row[2] for row in scored]


def collect_public_views_via_data_api(video_ids: list[str], *, format_map: dict[str, dict[str, str]] | None = None) -> list[dict[str, Any]]:
    """
    Collettore opzionale solo Data API v3 (videos.list -> views pubbliche).
    Nota trasparente: CTR, early retention e watch-time richiedono la separata
    YouTube Analytics API con scope 'yt-analytics.readonly' (non presente nel token base).
    Se mancano librerie o credenziali, restituisce [] senza interrompere la pipeline.
    """
    if not video_ids:
        return []
    cid = os.getenv("YT_CLIENT_ID")
    csec = os.getenv("YT_CLIENT_SECRET")
    rtok = os.getenv("YT_REFRESH_TOKEN")
    if not (cid and csec and rtok):
        logger.info("YouTube OAuth env vars absent; skipping API fetch and using inbox snapshot if present.")
        return []
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials(
            token=None,
            refresh_token=rtok,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=cid,
            client_secret=csec,
        )
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        resp = yt.videos().list(part="statistics,snippet", id=",".join(video_ids[:50])).execute()
        now_iso = _iso_utc(_utc_now())
        out: list[dict[str, Any]] = []
        for item in resp.get("items", []):
            vid = item["id"]
            stats = item.get("statistics", {})
            meta = (format_map or {}).get(vid, {})
            out.append({
                "video_id": vid,
                "format": meta.get("format", "short_9_16"),
                "topic_pool": meta.get("topic_pool", "core_data"),
                "window": meta.get("window", "72h"),
                "views": int(stats["viewCount"]) if "viewCount" in stats else None,
                "early_retention_pct": None,  # richiede YouTube Analytics API (yt-analytics.readonly)
                "ctr_pct": None,              # richiede YouTube Analytics API (yt-analytics.readonly)
                "watch_time_ratio": None,     # richiede YouTube Analytics API (yt-analytics.readonly)
                "fetched_at_utc": now_iso,
            })
        return out
    except Exception as exc:
        logger.warning("Data API metrics fetch skipped (%s).", exc)
        return []


def _load_metrics_inbox(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return list(payload.get("records", []))
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description="Bytefolk guardrailed analytics & tuning loop (4B)")
    parser.add_argument("--inbox", type=Path, default=ext2.METRICS_INBOX_PATH, help="JSON snapshot of metrics records.")
    parser.add_argument("--apply", action="store_true", help="Write state updates and JSONL decision log.")
    parser.add_argument("--rollback", action="store_true", help="Revert the last applied tuning step.")
    parser.add_argument("--report-out", type=Path, default=config.BUILD_DIR / "bytefolk_analytics_report" / "report.json")
    args = parser.parse_args()

    state = load_tuning_state()
    if args.rollback:
        restored, ok = rollback_last_tuning_step(state)
        if not ok:
            print("[SKIP] No rollback snapshot available.")
            return 0
        if args.apply:
            save_tuning_state(restored)
            append_decision_log({"action": "rollback", "at_utc": _iso_utc(_utc_now()), "brand_lock": ext2.BRAND_NAME})
        print(f"[OK] Rollback {'applied' if args.apply else 'simulated (dry-run)'}.")
        return 0

    records = _load_metrics_inbox(args.inbox)
    dry_run = not args.apply
    new_state, decisions = evaluate_and_tune(records, state, dry_run=dry_run)

    args.report_out.parent.mkdir(parents=True, exist_ok=True)
    args.report_out.write_text(
        json.dumps({"dry_run": dry_run, "records_loaded": len(records), "decisions": decisions}, indent=2) + "\n",
        encoding="utf-8",
    )
    if args.apply and decisions:
        save_tuning_state(new_state)
        for dec in decisions:
            append_decision_log(dec)

    print(f"[OK] Analytics loop done (dry_run={dry_run}, records={len(records)}, decisions={len(decisions)}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
