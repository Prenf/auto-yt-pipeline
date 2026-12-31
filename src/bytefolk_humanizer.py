from __future__ import annotations

import copy
import re
from collections import Counter
from typing import Any

import config
import config_bytefolk_ext as ext
from src.generate_script import SLOP_PHRASES
from src.ingest_sources import tokenize

NUM_TOKEN_RE = re.compile(r"\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?")
RAW_SSML_RE = re.compile(r"<[^>]+>")

# Nota: conteggi retorici scritti SEMPRE in lettere ("one/two/three")
# per mantenere il Fact Lock numerico assolutamente privo di falsi positivi.
DOMAIN_ANALOGIES: dict[str, str] = {
    "%": "Think of percentages like zoom lenses: they tell you direction fast, not how big the room is.",
    "million": "A million scales fast—picture filling an entire stadium, then repeating it week after week.",
    "billion": "A billion sounds abstract until you remember a thousand seconds is minutes, while a billion seconds is decades.",
    "centuries": "Spanning centuries turns noisy headlines into something closer to geological time.",
    "gw": "Think of a gigawatt like the steady output of a major power plant running flat out.",
    "twh": "Terawatt-hours measure real delivered energy, closer to fuel burned over a year than peak hype.",
    "default": "It behaves less like a coin toss and more like a thermostat nudged slowly off center.",
}

DRY_IRONY_LINES: tuple[str, ...] = (
    "Yes, the chart really looks that awkward once you zoom out.",
    "Strangely enough, reality ignores slide-deck averages.",
    "Turns out the footnote was doing most of the heavy lifting.",
)


def _extract_numeric_multiset(text: str) -> Counter[str]:
    return Counter(m.replace(",", "") for m in NUM_TOKEN_RE.findall(text or ""))


def verify_fact_lock(
    original_episode: dict[str, Any],
    candidate_episode: dict[str, Any],
    forbidden_numbers: list[str] | None = None,
) -> tuple[bool, str | None]:
    orig_text = " ".join(s["text"] for s in original_episode["narration_segments"])
    new_text = " ".join(s["text"] for s in candidate_episode["narration_segments"])

    # No raw SSML allowed (edge-tts rejects custom SSML).
    if RAW_SSML_RE.search(new_text):
        return False, "ssml_markup_detected"

    # Exact preservation of numeric tokens (no altered, dropped, or invented numbers).
    orig_nums = _extract_numeric_multiset(orig_text)
    new_nums = _extract_numeric_multiset(new_text)
    if new_nums != orig_nums:
        return False, f"numeric_multiset_mismatch:orig={dict(orig_nums)},new={dict(new_nums)}"

    lower_new = new_text.lower()
    # Every source name and non-generic unit cited originally must remain.
    for fact in original_episode.get("facts", []):
        src = str(fact.get("source_name", "")).strip().lower()
        if src and src in orig_text.lower() and src not in lower_new:
            return False, f"missing_source_attribution:{src}"
        unit = str(fact.get("unit", "")).strip().lower()
        if unit and unit != "count" and unit in orig_text.lower() and unit not in lower_new:
            return False, f"missing_unit:{unit}"

    # Anti-slop guard reused from existing generate_script.py (read-only import).
    for phrase in SLOP_PHRASES:
        if phrase in lower_new:
            return False, f"slop_phrase_detected:{phrase}"

    # Protect reserved long-form teaser numbers.
    if original_episode.get("is_teaser_for_longform", False) and forbidden_numbers:
        allowed = {str(f["value"]).lower() for f in original_episode.get("facts", [])}
        for num in forbidden_numbers:
            ns = str(num).strip().lower()
            if ns and ns not in allowed and ns in lower_new:
                return False, f"teaser_spoiler:{ns}"

    # Word count bounds per video profile.
    profile = config.VIDEO_PROFILES[candidate_episode["format"]]
    wc = len(new_text.split())
    if not (profile.min_words <= wc <= profile.max_words):
        return False, f"word_count_out_of_bounds:{wc}"

    # Preserve Short hook length and loop keyword anchor.
    if candidate_episode["format"] == "short_9_16":
        hook = candidate_episode["narration_segments"][0]["text"]
        close = candidate_episode["narration_segments"][-1]["text"]
        if len(hook.split()) > 24:
            return False, "short_hook_exceeds_24_words"
        if not (set(tokenize(hook)) & set(tokenize(close))):
            return False, "short_loop_anchor_lost"

    return True, None


def _pick_analogy(primary_unit: str) -> str:
    key = (primary_unit or "").strip().lower()
    if key in DOMAIN_ANALOGIES:
        return DOMAIN_ANALOGIES[key]
    for k, line in DOMAIN_ANALOGIES.items():
        if k != "default" and k in key:
            return line
    return DOMAIN_ANALOGIES["default"]


def humanize_episode_preserving_facts(
    episode: dict[str, Any],
    *,
    forbidden_numbers: list[str] | None = None,
    allow_spoken_brand: bool | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Additive post-processor injecting analogies, dry irony, setup->callback->payoff,
    and retention micro-segments while strictly locking all numbers, units, and sources.
    Returns (resulting_episode, humanizer_metadata).
    """
    original = copy.deepcopy(episode)
    candidate = copy.deepcopy(episode)
    segments = candidate["narration_segments"]
    is_short = candidate["format"] == "short_9_16"
    facts = candidate.get("facts", [])
    primary_unit = facts[0]["unit"] if facts else ""
    irony_idx = int(candidate["cluster_hash"][:2], 16) % len(DRY_IRONY_LINES)
    spoken_brand = ext.ALLOW_SPOKEN_BRAND_MENTION if allow_spoken_brand is None else allow_spoken_brand

    hook_tokens = tokenize(segments[0]["text"])
    callback_anchor = hook_tokens[0] if hook_tokens else "baseline"
    micro_segments: list[str] = []
    interrupts = 0

    if is_short:
        # Tight pacing: trim additions so Short stays <= 150 words and hook <= 24 words.
        if len(segments[0]["text"].split()) <= 20 and "—" not in segments[0]["text"]:
            if not segments[0]["text"].startswith("Quick contrast:"):
                segments[0]["text"] = f"Quick contrast: {segments[0]['text']}"
                interrupts += 1
        if len(segments) >= 3:
            add_line = f" Sanity check: {DRY_IRONY_LINES[irony_idx]}"
            if len(" ".join(s["text"] for s in segments).split()) + len(add_line.split()) <= 146:
                segments[2]["text"] = segments[2]["text"].rstrip() + add_line
                micro_segments.append("sanity_check")
                interrupts += 1
    else:
        # Long-form: cold-open contrast, analogy beat, midpoint callback, dry irony, optional brand nod.
        segments[0]["text"] = (
            "Intuition says one thing; the spreadsheet usually says another. "
            + segments[0]["text"]
        )
        interrupts += 1

        if len(segments) >= 3:
            segments[2]["text"] = segments[2]["text"].rstrip() + " " + _pick_analogy(primary_unit)
            micro_segments.append("analogy_beat")
            interrupts += 1

        mid = len(segments) // 2
        segments[mid]["text"] = (
            f"Pause for a quick sanity check on {callback_anchor}: "
            + segments[mid]["text"]
            + " " + DRY_IRONY_LINES[irony_idx]
        )
        micro_segments.append("callback_sanity_check")
        interrupts += 1

        brand_line = (
            f" That is the kind of baseline discipline {ext.BRAND_NAME} tracks every week."
            if spoken_brand
            else ""
        )
        segments[-1]["text"] = (
            f"One-line payoff back to {callback_anchor}: "
            + segments[-1]["text"].rstrip()
            + brand_line
        )
        micro_segments.append("one_line_payoff")

    # Enforce hard max_length <= 1200 chars per segment.
    for seg in segments:
        if len(seg["text"]) > 1180:
            return original, {
                "applied": False,
                "fact_lock_passed": True,
                "fallback_reason": "segment_length_limit",
                "callback_anchor": callback_anchor,
                "pattern_interrupts": 0,
                "micro_segments": [],
            }

    ok, err = verify_fact_lock(original, candidate, forbidden_numbers=forbidden_numbers)
    if not ok:
        return original, {
            "applied": False,
            "fact_lock_passed": False,
            "fallback_reason": err,
            "callback_anchor": callback_anchor,
            "pattern_interrupts": 0,
            "micro_segments": [],
        }

    return candidate, {
        "applied": True,
        "fact_lock_passed": True,
        "fallback_reason": None,
        "callback_anchor": callback_anchor,
        "pattern_interrupts": interrupts,
        "micro_segments": micro_segments,
        "spoken_mention_used": bool(spoken_brand and not is_short),
    }
