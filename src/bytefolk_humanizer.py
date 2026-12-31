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
```[cite: 9]

---

### File 25 — `src/bytefolk_topics.py`
**Dove va messo:** `src/bytefolk_topics.py`

```python
from __future__ import annotations

import re
from collections import Counter
from typing import Any

import config_bytefolk_ext as ext

# 4 Core pools + 6 Adjacent evergreen pools
TOPIC_POOLS: dict[str, dict[str, Any]] = {
    "core_tech": {
        "tier": "core",
        "keywords": ("software", "hardware", "chip", "ai", "cyber", "vulnerability", "network", "computing", "robot", "code", "breach"),
    },
    "core_science": {
        "tier": "core",
        "keywords": ("space", "orbit", "satellite", "nasa", "esa", "telescope", "artemis", "physics", "lab", "mission", "astronomy", "genome"),
    },
    "core_data": {
        "tier": "core",
        "keywords": ("data", "dataset", "metric", "survey", "index", "median", "rate", "trend", "population", "poverty", "literacy", "mortality"),
    },
    "core_infrastructure": {
        "tier": "core",
        "keywords": ("internet", "cable", "grid", "transport", "transit", "aviation", "water", "sanitation", "server", "bandwidth", "fiber"),
    },
    "math_probability_paradoxes": {
        "tier": "adjacent",
        "keywords": ("probability", "paradox", "bayes", "odds", "simpson", "birthday", "monty", "survivorship", "variance", "correlation", "sample"),
    },
    "engineering_failures_postmortems": {
        "tier": "adjacent",
        "keywords": ("failure", "post-mortem", "outage", "crash", "recall", "defect", "collapse", "bug", "incident", "root cause", "bottleneck"),
    },
    "economics_incentives_numbers": {
        "tier": "adjacent",
        "keywords": ("incentive", "price", "cost", "subsidy", "tax", "inflation", "wage", "productivity", "market", "tariff", "trade"),
    },
    "history_standards_protocols": {
        "tier": "adjacent",
        "keywords": ("standard", "protocol", "rfc", "iso", "ascii", "unicode", "metric", "gauge", "utc", "container", "time zone", "legacy"),
    },
    "everyday_physics_human_behavior": {
        "tier": "adjacent",
        "keywords": ("traffic", "queue", "sleep", "time use", "working hours", "trust", "happiness", "friction", "acoustics", "optics", "habit"),
    },
    "environmental_energy_systems": {
        "tier": "adjacent",
        "keywords": ("energy", "solar", "wind", "nuclear", "battery", "co2", "emissions", "methane", "climate", "grid", "renewable", "heat"),
    },
}

# Suggerimenti di feed pubblici per SOURCE_FEEDS_JSON.
# ASSUNZIONE: i domini provengono da e; verificare gli URL RSS esatti via `curl.exe -I`.
SUGGESTED_EXPANDED_FEEDS: list[dict[str, str]] = [
    {
        "name": "Our World in Data",
        "url": "https://ourworldindata.org/atom.xml",
        "fallback_page_url": "https://ourworldindata.org/",
        "domain_hint": "data",
    },
    {
        "name": "NASA News Releases",
        "url": "https://www.nasa.gov/news-release/feed/",
        "fallback_page_url": "https://www.nasa.gov/news/",
        "domain_hint": "science",
    },
]


def classify_topic_pool(topic: str, tokens: list[str] | None = None) -> tuple[str, str]:
    haystack = " ".join([topic or ""] + list(tokens or [])).lower()
    best_pool = "core_data"
    best_score = 0

    for pool_id, cfg in TOPIC_POOLS.items():
        score = 0
        for kw in cfg["keywords"]:
            if " " in kw:
                if kw in haystack:
                    score += 2
            elif re.search(rf"\b{re.escape(kw)}", haystack):
                score += 1
        if score > best_score:
            best_score = score
            best_pool = pool_id

    return best_pool, str(TOPIC_POOLS[best_pool]["tier"])


def _recent_pool_counts(seen_state: dict[str, Any], window: int | None = None) -> tuple[Counter[str], int]:
    topics = seen_state.get("topics", [])[-int(window or ext.TOPIC_LOOKBACK_WINDOW):]
    counts: Counter[str] = Counter()
    adjacent_total = 0
    for entry in topics:
        pool_id = entry.get("topic_pool")
        if pool_id not in TOPIC_POOLS:
            pool_id, tier = classify_topic_pool(str(entry.get("topic", "")), entry.get("tokens", []))
        else:
            tier = TOPIC_POOLS[pool_id]["tier"]
        counts[pool_id] += 1
        if tier == "adjacent":
            adjacent_total += 1
    return counts, adjacent_total


def rerank_candidates_balanced(
    candidates: list[dict[str, Any]],
    seen_state: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Re-rank clusters to prevent looping on the same narrow tech pool while preserving
    Bytefolk's core identity (adjacent pools capped near ADJACENT_POOL_MAX_RATIO).
    """
    if not candidates:
        return []
    counts, adjacent_used = _recent_pool_counts(seen_state)
    history_len = min(len(seen_state.get("topics", [])), ext.TOPIC_LOOKBACK_WINDOW)
    current_adj_ratio = (adjacent_used / history_len) if history_len > 0 else 0.0
    favor_core = current_adj_ratio >= ext.ADJACENT_POOL_MAX_RATIO

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for idx, cand in enumerate(candidates):
        pool_id, tier = classify_topic_pool(str(cand.get("topic", "")), cand.get("tokens", []))
        base_quality = len(cand.get("sources", [])) * 2.0 + len(cand.get("facts", [])) * 0.8
        # Anti-loop penalty proportional to recent frequency of the same pool.
        penalty = counts.get(pool_id, 0) * 1.4
        tier_bonus = 0.0
        if favor_core:
            tier_bonus = 2.0 if tier == "core" else -1.5
        elif tier == "adjacent" and counts.get(pool_id, 0) == 0:
            tier_bonus = 1.6  # encourages fresh adjacent evergreen variety

        enriched = dict(cand)
        enriched["topic_pool"] = pool_id
        enriched["pool_tier"] = tier
        scored.append((base_quality + tier_bonus - penalty, -idx, enriched))

    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [row[2] for row in scored]
```[cite: 9]

---

### File 26 — `src/bytefolk_description.py`
**Dove va messo:** `src/bytefolk_description.py`

```python
from __future__ import annotations

import copy
import re
from typing import Any

import config_bytefolk_ext_v2 as ext2
from src.bytefolk_humanizer import verify_fact_lock

TAG_STRIP_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def _clean_text(raw: str) -> str:
    return WS_RE.sub(" ", TAG_STRIP_RE.sub("", raw or "")).strip()


def _select_clean_hashtags(topic_pool: str | None = None, extra_tags: list[str] | None = None) -> list[str]:
    """Genera tra 3 e 5 hashtag puliti e pertinenti, iniziando sempre con #Bytefolk."""
    ordered: list[str] = list(ext2.BASE_HASHTAGS_EN)
    pool_tag = ext2.POOL_HASHTAG_MAP.get(topic_pool or "")
    if pool_tag:
        ordered.append(pool_tag)
    for raw in extra_tags or []:
        cleaned = re.sub(r"[^A-Za-z0-9]", "", str(raw))
        if cleaned:
            tag = f"#{cleaned}"
            if tag.lower() not in {t.lower() for t in ordered}:
                ordered.append(tag)
        if len(ordered) >= 5:
            break

    deduped: list[str] = []
    seen_lower: set[str] = set()
    for tag in ordered:
        low = tag.lower()
        if low not in seen_lower:
            deduped.append(tag)
            seen_lower.add(low)
    return deduped[:5]


def build_bytefolk_description(
    *,
    hook_sentences: str,
    topic_pool: str | None = None,
    sources: list[dict[str, str]] | None = None,
    chapter_lines: list[str] | None = None,
    extra_tags: list[str] | None = None,
    max_chars: int = ext2.MAX_YT_DESCRIPTION_CHARS,
) -> str:
    """
    Costruisce una descrizione YouTube deterministica in inglese (en):
    - Top dinamico (1-2 frasi hook, zero keyword stuffing)
    - Eventuali capitoli e fonti verificate
    - Footer statico Bytefolk identico su ogni video + soft subscribe + 3-5 hashtag
    """
    hook_clean = _clean_text(hook_sentences)
    if len(hook_clean) > 360:
        hook_clean = hook_clean[:357].rsplit(" ", 1)[0] + "..."

    hashtags = _select_clean_hashtags(topic_pool=topic_pool, extra_tags=extra_tags)
    footer_block = "\n\n".join([
        f"—\n{ext2.FIXED_CHANNEL_IDENTITY_EN}",
        ext2.SOURCE_TRANSPARENCY_NOTE_EN,
        ext2.SOFT_SUBSCRIBE_LINE_EN,
        " ".join(hashtags),
    ])

    optional_sections: list[str] = []
    if chapter_lines:
        clean_chapters = [_clean_text(line) for line in chapter_lines if _clean_text(line)]
        if clean_chapters:
            optional_sections.append("Chapters:\n" + "\n".join(clean_chapters))

    if sources:
        src_lines: list[str] = []
        for s in sources[:8]:
            name = _clean_text(str(s.get("name") or s.get("source_name") or ""))
            url = _clean_text(str(s.get("url") or ""))
            if name and url.startswith(("https://", "http://")):
                src_lines.append(f"- {name}: {url}")
            elif name:
                src_lines.append(f"- {name}")
        if src_lines:
            optional_sections.append("Sources:\n" + "\n".join(src_lines))

    def _assemble(top: str, opt: list[str]) -> str:
        parts = [p for p in ([top] + opt + [footer_block]) if p]
        return "\n\n".join(parts)

    desc = _assemble(hook_clean, optional_sections)
    # Tronca solo sezioni opzionali se si supera il limite YouTube di 5000 caratteri.
    while len(desc) > max_chars and optional_sections:
        optional_sections.pop()
        desc = _assemble(hook_clean, optional_sections)
    if len(desc) > max_chars:
        budget = max(0, max_chars - len(footer_block) - 4)
        desc = _assemble(hook_clean[:budget].rstrip(), [])
    return desc


def maybe_append_soft_subscribe_line(
    episode: dict[str, Any],
    *,
    forbidden_numbers: list[str] | None = None,
    enable_spoken: bool | None = None,
    allow_on_screen: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Delta additivo per Sezioni 3 e 4C: aggiunge una sola riga asciutta di soft subscribe
    alla FINE dell'ultimo segmento (mai sull'hook/payoff), solo su episodi selezionati,
    mantenendo Fact Lock e watermark 'Bytefolk' invariati.
    """
    use_spoken = ext2.ENABLE_SPOKEN_SUBSCRIBE if enable_spoken is None else enable_spoken
    original = copy.deepcopy(episode)
    meta: dict[str, Any] = {
        "spoken_applied": False,
        "on_screen_note": ext2.ON_SCREEN_SUBSCRIBE_NOTE_EN if allow_on_screen else None,
        "brand_lock": ext2.BRAND_NAME,
        "fallback_reason": None,
    }
    if not use_spoken:
        return original, meta

    chash = str(episode.get("cluster_hash") or "00")
    seed = int(chash[:2], 16) if len(chash) >= 2 else 0
    if (seed % ext2.SPOKEN_SUBSCRIBE_CADENCE) != 0:
        meta["fallback_reason"] = "cadence_skip"
        return original, meta

    candidate = copy.deepcopy(episode)
    segments = candidate.get("narration_segments", [])
    if not segments:
        meta["fallback_reason"] = "no_segments"
        return original, meta

    line = ext2.SPOKEN_SUBSCRIBE_LINES_EN[seed % len(ext2.SPOKEN_SUBSCRIBE_LINES_EN)]
    appended = segments[-1]["text"].rstrip() + " " + line
    if len(appended) > 1180:
        meta["fallback_reason"] = "segment_length_limit"
        return original, meta
    segments[-1]["text"] = appended

    ok, err = verify_fact_lock(original, candidate, forbidden_numbers=forbidden_numbers)
    if not ok:
        meta["fallback_reason"] = err
        return original, meta

    meta["spoken_applied"] = True
    return candidate, meta
```[cite: 8]

Una volta salvati questi tre file in `src/`, la cartella è completa e puoi passare alla verifica dei workflow su GitHub Actions.
