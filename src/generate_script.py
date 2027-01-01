from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

import jsonschema

import config
from src.ingest_sources import tokenize

# Riutilizzata in sola lettura da src/bytefolk_humanizer.py
SLOP_PHRASES: tuple[str, ...] = (
    "in today's fast-paced world",
    "game-changer",
    "you won't believe",
    "smash that like",
    "mind-blowing",
    "buckle up",
    "let's dive in",
    "delve into",
    "tapestry of",
    "at the end of the day",
    "without further ado",
    "secret they don't want you to know",
)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clean_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _safe_title(topic: str, format_name: str) -> str:
    clean = _clean_whitespace(topic)
    if format_name == "short_9_16":
        title = f"{clean} Explained" if len(clean) <= 86 else clean
    else:
        title = f"Why {clean} Matters — The Real Baseline" if len(clean) <= 62 else clean
    return title[:100]


def _unit_phrase(fact: dict[str, Any]) -> str:
    val = str(fact["value"])
    unit = str(fact.get("unit") or "").strip()
    if not unit or unit.lower() == "count":
        return val
    if unit == "%":
        return val if "%" in val else f"{val}%"
    if unit.lower() in val.lower():
        return val
    return f"{val} {unit}"


def _build_short_episode_payload(candidate: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    topic = _clean_whitespace(candidate["topic"])
    short_topic = " ".join(topic.split()[:6])
    facts = candidate["facts"]
    f1 = facts[0]
    f1_val_unit = _unit_phrase(f1)
    f1_src = str(f1["source_name"]).strip()
    anchor_words = tokenize(short_topic)
    anchor = anchor_words[0] if anchor_words else "baseline"

    if len(facts) >= 2:
        f2 = facts[1]
        f2_phrase = f"alongside {_unit_phrase(f2)} reported by {f2['source_name']}"
        f2_ids = [f1["fact_id"], f2["fact_id"]]
    else:
        f2_phrase = f"the scale behind {f1_val_unit}"
        f2_ids = [f1["fact_id"]]

    segments = [
        {
            "segment_id": "S1",
            "role": "hook",
            "chapter_title": "Hook",
            "text": _clean_whitespace(f"Why does {f1_val_unit} flip how we read {short_topic}?"),
            "fact_ids": [f1["fact_id"]],
            "visual_cue_id": "C1",
        },
        {
            "segment_id": "S2",
            "role": "evidence",
            "chapter_title": "Core Data",
            "text": _clean_whitespace(
                f"According to {f1_src}, the key benchmark sits at {f1_val_unit}. "
                f"That single figure frames the real {anchor} shift before headlines exaggerate the noise."
            ),
            "fact_ids": [f1["fact_id"]],
            "visual_cue_id": "C2",
        },
        {
            "segment_id": "S3",
            "role": "evidence",
            "chapter_title": "Baseline",
            "text": _clean_whitespace(
                f"Viewed next to long-run records, {f2_phrase} shows why raw intuition misreads compounding effects and rare swings across public datasets."
            ),
            "fact_ids": f2_ids,
            "visual_cue_id": "C3",
        },
        {
            "segment_id": "S4",
            "role": "loop_cta",
            "chapter_title": "Takeaway",
            "text": _clean_whitespace(
                f"So check the baseline behind {anchor} whenever {f1_val_unit} headlines show up in {f1_src} summaries."
            ),
            "fact_ids": [f1["fact_id"]],
            "visual_cue_id": "C4",
        },
    ]

    chart_vals = [100.0, 50.0]
    chart_labels = ["Reference", f1["fact_id"]]
    num_match = re.search(r"\d+(?:\.\d+)?", str(f1["value"]).replace(",", ""))
    if num_match:
        v = float(num_match.group(0))
        chart_vals = [round(max(v * 0.4, 1.0), 1), v]
        chart_labels = ["Low Range", f"Reported ({f1['unit']})"]

    visual_cues = [
        {
            "cue_id": "C1",
            "type": "ken_burns",
            "title": short_topic,
            "payload": {
                "headline": short_topic,
                "stat": str(f1["value"]),
                "body": "Comparing intuition against the verified baseline.",
                "source": f1_src,
            },
        },
        {
            "cue_id": "C2",
            "type": "chart",
            "title": f"{short_topic} Benchmark",
            "payload": {
                "labels": chart_labels,
                "values": chart_vals,
                "unit": str(f1["unit"]),
                "source": f1_src,
            },
        },
        {
            "cue_id": "C3",
            "type": "html_card",
            "title": "Context Check",
            "payload": {
                "headline": "Look Past the Headline",
                "stat": str(facts[1]["value"]) if len(facts) >= 2 else str(f1["value"]),
                "body": "Long-run baselines reveal whether a figure is rare or routine.",
                "source": f1_src,
            },
        },
        {
            "cue_id": "C4",
            "type": "html_card",
            "title": "Takeaway",
            "payload": {
                "headline": "Check the Denominator First",
                "stat": "",
                "body": f"Verified against {f1_src}.",
                "source": f1_src,
            },
        },
    ]
    return segments, visual_cues


def _build_long_episode_payload(candidate: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    topic = _clean_whitespace(candidate["topic"])
    short_topic = " ".join(topic.split()[:7])
    facts = candidate["facts"]
    f1 = facts[0]
    f1_val_unit = _unit_phrase(f1)
    f1_src = str(f1["source_name"]).strip()
    anchor_words = tokenize(short_topic)
    anchor = anchor_words[0] if anchor_words else "baseline"

    extra_fact_line = ""
    extra_ids = [f1["fact_id"]]
    if len(facts) >= 2:
        f2 = facts[1]
        extra_fact_line = f" Companion evidence from {f2['source_name']} records {_unit_phrase(f2)} as the supporting reference point."
        extra_ids.append(f2["fact_id"])

    # Ogni segmento resta ~90-115 parole (< 800 char) per un totale > 550 parole, lasciando spazio a Humanizer e Soft Subscribe.
    segments = [
        {
            "segment_id": "S1",
            "role": "hook",
            "chapter_title": "Opening Baseline",
            "text": _clean_whitespace(
                f"When people first look at {short_topic}, they usually underestimate how quickly small structural rules reshape the result. "
                f"The anchor figure in {f1_src} stands at {f1_val_unit}. Without context, that number can sound either suspiciously small or wildly exaggerated. "
                f"Over the next few minutes, we will unpack what actually drives the {anchor} pattern, why everyday intuition slips on this kind of system, "
                f"and how public records separate real thresholds from noisy commentary."
            ),
            "fact_ids": [f1["fact_id"]],
            "visual_cue_id": "C1",
        },
        {
            "segment_id": "S2",
            "role": "evidence",
            "chapter_title": "What the Source Shows",
            "text": _clean_whitespace(
                f"Start with the verified figure documented by {f1_src}: {f1_val_unit}.{extra_fact_line} "
                f"Good analysis always locks down the definition before jumping to a theory. "
                f"Whenever a benchmark enters public debate, half the confusion comes from comparing incompatible denominators, mixed time horizons, or incomplete samples. "
                f"Here, reading the source line directly keeps our baseline clean and prevents silent drift between what was measured and what gets repeated in headlines."
            ),
            "fact_ids": extra_ids,
            "visual_cue_id": "C2",
        },
        {
            "segment_id": "S3",
            "role": "context",
            "chapter_title": "Why Intuition Slips",
            "text": _clean_whitespace(
                f"Human intuition evolved for local, linear feedback, where doubling effort roughly doubles output. "
                f"Systems connected to {short_topic} rarely behave in straight lines. Pairs multiply faster than headcount, coordination costs compound silently, "
                f"and physical constraints impose hard floors that casual estimates ignore. "
                f"That gap between straight-line expectations and actual system mechanics explains why the reported figure of {f1_val_unit} keeps catching careful observers off guard. "
                f"Once you visualize the full distribution instead of a single isolated example, the surprise turns into predictable math."
            ),
            "fact_ids": [f1["fact_id"]],
            "visual_cue_id": "C3",
        },
        {
            "segment_id": "S4",
            "role": "analysis",
            "chapter_title": "Outliers and Edge Cases",
            "text": _clean_whitespace(
                f"Another common trap appears when a single loud outlier dominates the story about {short_topic}. "
                f"Crowd averages hide uneven clusters, while extreme examples grab memory far more easily than typical baselines. "
                f"Checking both the median behavior and the tail conditions prevents overreacting to one unusual period. "
                f"Engineers and statisticians test sensitivity by asking what happens if the edge conditions shift slightly. "
                f"When the main mechanism holds steady across reasonable assumptions, the finding deserves attention; when it collapses immediately, it was only noise."
            ),
            "fact_ids": [],
            "visual_cue_id": "C4",
        },
        {
            "segment_id": "S5",
            "role": "implications",
            "chapter_title": "Practical Implications",
            "text": _clean_whitespace(
                f"Why does understanding {anchor} matter outside a textbook? Because real infrastructure, software protocols, risk models, and energy budgets "
                f"are built on top of thresholds just like {f1_val_unit}. Designers who ignore the underlying curve end up patching symptoms instead of fixing root causes. "
                f"Meanwhile, teams who measure baselines consistently catch bottlenecks early, avoid brittle assumptions, and communicate uncertainty honestly "
                f"instead of promising perfection from incomplete records. Clean models do not eliminate surprises, but they make blind spots much smaller."
            ),
            "fact_ids": [f1["fact_id"]],
            "visual_cue_id": "C5",
        },
        {
            "segment_id": "S6",
            "role": "takeaway",
            "chapter_title": "Key Takeaway",
            "text": _clean_whitespace(
                f"Stepping back from {short_topic}, the lasting lesson is straightforward: keep the {anchor} benchmark tied to its exact source, "
                f"remember why {f1_val_unit} from {f1_src} sits where it does, and always inspect the denominator before trusting a dramatic summary. "
                f"Curiosity works best when paired with calm verification, clear definitions, and a willingness to zoom out past the loudest chart on the page. "
                f"That baseline habit pays off across tech, science, engineering, and everyday data decisions alike."
            ),
            "fact_ids": [f1["fact_id"]],
            "visual_cue_id": "C6",
        },
    ]

    chart_vals = [100.0, 50.0, 75.0]
    chart_labels = ["Early", "Reported", "Target Check"]
    num_match = re.search(r"\d+(?:\.\d+)?", str(f1["value"]).replace(",", ""))
    if num_match:
        v = float(num_match.group(0))
        chart_vals = [round(max(v * 0.35, 1.0), 1), v, round(v * 0.8, 1)]
        chart_labels = ["Low Ref", f"Source ({f1['unit']})", "Median Ref"]

    visual_cues = [
        {
            "cue_id": "C1",
            "type": "ken_burns",
            "title": short_topic,
            "payload": {
                "headline": short_topic,
                "stat": str(f1["value"]),
                "body": "Separating structural rules from casual intuition.",
                "source": f1_src,
            },
        },
        {
            "cue_id": "C2",
            "type": "chart",
            "title": "Source Benchmark",
            "payload": {
                "labels": chart_labels,
                "values": chart_vals,
                "unit": str(f1["unit"]),
                "source": f1_src,
            },
        },
        {
            "cue_id": "C3",
            "type": "html_card",
            "title": "Outlier vs Crowd",
            "payload": {
                "headline": "Why Intuition Misses the Curve",
                "stat": str(facts[1]["value"]) if len(facts) >= 2 else str(f1["value"]),
                "body": "Non-linear systems bend faster than straight-line mental models.",
                "source": f1_src,
            },
        },
        {
            "cue_id": "C4",
            "type": "html_card",
            "title": "Mixed Perspectives",
            "payload": {
                "headline": "Check Median and Tails",
                "stat": "",
                "body": "Never judge a distribution by one noisy headline.",
                "source": f1_src,
            },
        },
        {
            "cue_id": "C5",
            "type": "html_card",
            "title": "Real-World Impact",
            "payload": {
                "headline": "Built on Verified Baselines",
                "stat": str(f1["value"]),
                "body": "Protocols, grids, and risk models rely on honest measurements.",
                "source": f1_src,
            },
        },
        {
            "cue_id": "C6",
            "type": "html_card",
            "title": "Takeaway",
            "payload": {
                "headline": "Verify the Denominator",
                "stat": "",
                "body": f"Source-locked summary grounded in {f1_src}.",
                "source": f1_src,
            },
        },
    ]
    return segments, visual_cues


def build_and_validate_episode(candidate: dict[str, Any], format_name: str) -> dict[str, Any]:
    if format_name not in config.VIDEO_PROFILES:
        raise ValueError(f"Unsupported format: {format_name!r}")
    if not candidate.get("facts"):
        raise ValueError("Candidate has no verified facts.")

    if format_name == "short_9_16":
        segments, visual_cues = _build_short_episode_payload(candidate)
    else:
        segments, visual_cues = _build_long_episode_payload(candidate)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    chash = str(candidate["cluster_hash"])
    sources = candidate.get("sources") or [{"name": candidate["facts"][0]["source_name"], "url": candidate["facts"][0].get("source_url", "")}]
    base_desc = f"{segments[0]['text']} Sources: {', '.join(s['name'] for s in sources[:5])}."
    tags = ["Bytefolk", "Science", "Data", "Explainer"] + [t.capitalize() for t in candidate.get("tokens", [])[:6]]

    episode: dict[str, Any] = {
        "episode_id": f"{'sh' if format_name == 'short_9_16' else 'lg'}_{ts}_{chash[:6]}",
        "format": format_name,
        "cluster_hash": chash,
        "topic": str(candidate["topic"]),
        "title": _safe_title(candidate["topic"], format_name),
        "description": base_desc[:5000],
        "tags": tags[:15],
        "is_teaser_for_longform": bool(candidate.get("is_teaser_for_longform", False)),
        "created_at_utc": _utc_iso(),
        "sources": [{"name": str(s["name"]), "url": str(s.get("url") or "")} for s in sources],
        "facts": candidate["facts"],
        "narration_segments": segments,
        "visual_cues": visual_cues,
        # Ganci multilingua riservati (intatti e disattivati)
        "locales": {"es": None, "de": None, "fr": None, "ja": None, "it": None},
        "bytefolk_ext": None,
    }

    schema = json.loads(config.EPISODE_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(instance=episode, schema=schema)
    return episode
