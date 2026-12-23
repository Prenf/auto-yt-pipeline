from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

import jsonschema

import config
from src.ingest_sources import iso_utc, tokenize, utc_now

SLOP_PHRASES = (
    "in today's fast-paced world",
    "dive deep",
    "deep dive into",
    "game-changer",
    "game changer",
    "you won't believe",
    "mind-blowing",
    "delve into",
    "buckle up",
    "unlock the secrets",
    "revolutionize",
    "ever-evolving landscape",
    "let's jump right in",
    "at the end of the day",
    "tapestry",
    "shocking truth",
    "smash that like",
    "without further ado",
)

UNIT_PATTERN = re.compile(
    r"(%|percent|percentage|million|billion|trillion|thousand|GW|MW|TW|TWh|GWh|MWh|kWh|"
    r"FLOP|TB|GB|MB|GHz|MHz|nm|km|kg|ms|°C|centuries|century|decades|decade|years|year|times|\bx\b|count)",
    re.IGNORECASE,
)


def _clean_title(text: str, limit: int = 92) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3].rsplit(" ", 1)[0] + "..."


def _find_matching_stock_clip(tokens: list[str]) -> str | None:
    if not config.STOCK_CLIPS_DIR.exists():
        return None
    clips = sorted(config.STOCK_CLIPS_DIR.glob("*.mp4"))
    token_set = set(tokens)
    for clip in clips:
        stem_tokens = set(re.findall(r"[a-z0-9]{3,}", clip.stem.lower()))
        if stem_tokens & token_set:
            return clip.name
    return None


def _build_chart_cue(
    cue_id: str,
    title: str,
    facts: list[dict[str, Any]],
    subtitle: str,
) -> dict[str, Any]:
    numeric_facts = [f for f in facts if isinstance(f.get("numeric_value"), (int, float))]
    chart_items = [
        {
            "label": f["label"][:28],
            "value": float(f["numeric_value"]),
            "display": f["value"],
            "unit": f["unit"],
        }
        for f in numeric_facts[:5]
    ]
    source_label = ", ".join(dict.fromkeys(f["source_name"] for f in facts[:3]))
    return {
        "cue_id": cue_id,
        "type": "chart",
        "title": title[:110],
        "fallback_type": "html_card",
        "payload": {
            "subtitle": subtitle[:110],
            "series": chart_items,
            "source": source_label,
        },
    }


def _build_card_cue(
    cue_id: str,
    cue_type: str,
    kicker: str,
    title: str,
    stat: str,
    body: str,
    source: str,
) -> dict[str, Any]:
    return {
        "cue_id": cue_id,
        "type": cue_type,
        "title": title[:110],
        "fallback_type": "html_card",
        "payload": {
            "kicker": kicker[:40],
            "headline": title[:100],
            "stat": stat[:32],
            "body": body[:200],
            "source": source[:80],
        },
    }


def _build_short_episode(candidate: dict[str, Any], episode_id: str, now_str: str) -> dict[str, Any]:
    topic = candidate["topic"]
    short_topic = _clean_title(topic, 72)
    facts = candidate["facts"][:3]
    primary = facts[0]
    is_teaser = bool(candidate.get("is_teaser_for_longform", False))
    source_names = ", ".join(dict.fromkeys(f["source_name"] for f in facts))
    matched_clip = _find_matching_stock_clip(candidate.get("tokens", []))

    if is_teaser:
        hook_text = (
            f"What does the latest {primary['source_name']} data reveal about {short_topic}?"
        )
    else:
        hook_text = (
            f"Why does {primary['value']} stand out in {short_topic}?"
        )

    evidence_text_1 = (
        f"According to {primary['source_name']}, the metric for {primary['label'].lower()} "
        f"stands at {primary['value']} ({primary['unit']})."
    )
    if len(facts) >= 2:
        f2 = facts[1]
        evidence_text_2 = (
            f"Placed alongside that figure, {f2['label'].lower()} registers {f2['value']}, "
            f"confirming why single headlines hide the real baseline."
        )
    else:
        evidence_text_2 = (
            f"Single figures rarely tell the full story, so comparing {primary['value']} "
            f"against long-run baselines prevents misreading short-term swings."
        )

    if is_teaser:
        close_text = (
            f"That secondary indicator of {primary['value']} sets up the bigger question: "
            f"what shifted beneath {short_topic}?"
        )
    else:
        close_text = (
            f"So whenever {short_topic} returns to the news, anchor the claim to "
            f"{primary['value']} and check the baseline from {primary['source_name']}."
        )

    cues: list[dict[str, Any]] = [
        _build_card_cue(
            "C1",
            "ken_burns",
            "DATA BRIEF",
            short_topic,
            primary["value"],
            f"Verified signal from {source_names}",
            source_names,
        ),
        _build_chart_cue(
            "C2",
            f"Key Figures: {short_topic[:45]}",
            facts,
            f"Reported values ({primary['unit']})",
        ),
    ]
    if matched_clip:
        cues.append(
            {
                "cue_id": "C3",
                "type": "stock_clip",
                "title": "Baseline Context",
                "clip_hint": matched_clip,
                "fallback_type": "html_card",
                "payload": {
                    "kicker": "CONTEXT",
                    "headline": "Why Baselines Matter",
                    "stat": f"{len(facts)} FACTS",
                    "body": f"Cross-check trend direction, unit scale, and publication date ({primary['published_at'][:10]}).",
                    "source": source_names,
                },
            }
        )
    else:
        cues.append(
            _build_card_cue(
                "C3",
                "html_card",
                "METHOD CHECK",
                "Compare Scale Before Reacting",
                f"{len(facts)} METRICS",
                f"Units checked: {primary['unit']}. Source date: {primary['published_at'][:10]}.",
                source_names,
            )
        )
    cues.append(
        _build_card_cue(
            "C4",
            "html_card",
            "KEY TAKEAWAY",
            "Read the Number, Not the Hype",
            primary["value"],
            f"Sources: {source_names}. Full links in description.",
            source_names,
        )
    )

    segments = [
        {
            "segment_id": "S1",
            "role": "hook",
            "chapter_title": "Hook",
            "text": hook_text,
            "fact_ids": [primary["fact_id"]],
            "visual_cue_id": "C1",
        },
        {
            "segment_id": "S2",
            "role": "evidence",
            "chapter_title": "Primary Metric",
            "text": evidence_text_1,
            "fact_ids": [primary["fact_id"]],
            "visual_cue_id": "C2",
        },
        {
            "segment_id": "S3",
            "role": "evidence",
            "chapter_title": "Comparison",
            "text": evidence_text_2,
            "fact_ids": [f["fact_id"] for f in facts[:2]],
            "visual_cue_id": "C3",
        },
        {
            "segment_id": "S4",
            "role": "loop_cta",
            "chapter_title": "Loop Takeaway",
            "text": close_text,
            "fact_ids": [primary["fact_id"]],
            "visual_cue_id": "C4",
        },
    ]

    seo_title = _clean_title(
        f"{short_topic}: What the Data Shows #Shorts"
        if is_teaser
        else f"{primary['value']} Explained: {short_topic} #Shorts",
        98,
    )
    source_lines = "\n".join(
        f"- {s['source_name']}: {s['source_url']} ({s['published_at'][:10]})"
        for s in candidate["sources"][:4]
    )
    disclosure = config.LOCALES_CONFIG["en"]["synthetic_disclosure"]
    description = (
        f"A concise data brief on {topic}.\n\n"
        f"Sources referenced:\n{source_lines}\n\n"
        f"{disclosure}\n\n"
        "#Science #Data #Technology #Shorts"
    )
    tags = list(
        dict.fromkeys(
            ["data", "science", "technology", "analytics", "shorts", candidate.get("domain_hint", "tech")]
            + [t for t in candidate.get("tokens", [])[:5] if len(t) <= 20]
        )
    )[:12]

    return _wrap_episode(
        episode_id=episode_id,
        format_name="short_9_16",
        topic=topic,
        cluster_hash=candidate["cluster_hash"],
        reserved_for_longform=bool(candidate.get("reserved_for_longform", False)),
        is_teaser=is_teaser,
        cooldown_until=candidate["cooldown_until"],
        now_str=now_str,
        facts=facts,
        segments=segments,
        cues=cues,
        seo_title=seo_title,
        description=description,
        tags=tags,
    )


def _build_long_episode(candidate: dict[str, Any], episode_id: str, now_str: str) -> dict[str, Any]:
    topic = candidate["topic"]
    short_topic = _clean_title(topic, 76)
    facts = candidate["facts"][:6]
    sources = candidate["sources"]
    source_names = ", ".join(dict.fromkeys(s["source_name"] for s in sources))
    f0 = facts[0]
    matched_clip = _find_matching_stock_clip(candidate.get("tokens", []))

    cues: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []

    cues.append(
        _build_card_cue(
            "C1",
            "ken_burns",
            "DATA BRIEFING",
            short_topic,
            f0["value"],
            f"{len(facts)} verified figures across {len(sources)} public record(s).",
            source_names,
        )
    )
    segments.append(
        {
            "segment_id": "S1",
            "role": "hook",
            "chapter_title": "The Core Question",
            "text": (
                f"When analysts examine {short_topic}, one number immediately anchors the discussion: "
                f"{f0['value']} for {f0['label'].lower()}. Yet a headline figure rarely explains "
                f"what changed, how reliable the measurement is, or what baseline makes it meaningful. "
                f"In this briefing we review {len(facts)} verified metrics drawn from {source_names} "
                f"to separate measurable signal from noise."
            ),
            "fact_ids": [f0["fact_id"]],
            "visual_cue_id": "C1",
        }
    )

    cues.append(
        _build_chart_cue(
            "C2",
            "Reported Indicators Overview",
            facts,
            "Verified extracted values with published units",
        )
    )
    segments.append(
        {
            "segment_id": "S2",
            "role": "context",
            "chapter_title": "Source Landscape",
            "text": (
                f"Our dataset brings together {len(sources)} public source reference"
                f"{'s' if len(sources) != 1 else ''} including {source_names}. "
                f"The earliest timestamp visible in the record references {f0['published_at'][:10]}. "
                f"Rather than summarizing commentary, we isolate each reported quantity alongside "
                f"its explicit unit so comparisons stay transparent and verifiable."
            ),
            "fact_ids": [f["fact_id"] for f in facts],
            "visual_cue_id": "C2",
        }
    )

    for idx, fact in enumerate(facts[:4], start=1):
        cue_id = f"C{idx + 2}"
        seg_id = f"S{idx + 2}"
        if idx == 2 and matched_clip:
            cues.append(
                {
                    "cue_id": cue_id,
                    "type": "stock_clip",
                    "title": f"Indicator {idx}: {fact['label']}",
                    "clip_hint": matched_clip,
                    "fallback_type": "html_card",
                    "payload": {
                        "kicker": f"METRIC {idx}",
                        "headline": fact["label"],
                        "stat": fact["value"],
                        "body": f"Unit: {fact['unit']}. Source: {fact['source_name']}.",
                        "source": fact["source_name"],
                    },
                }
            )
        elif idx % 2 == 1:
            cues.append(
                _build_card_cue(
                    cue_id,
                    "html_card",
                    f"METRIC {idx}",
                    fact["label"],
                    fact["value"],
                    f"Measured in {fact['unit']}. Published reference date: {fact['published_at'][:10]}.",
                    fact["source_name"],
                )
            )
        else:
            pair = [f0, fact] if fact["fact_id"] != f0["fact_id"] else facts[:2]
            cues.append(
                _build_chart_cue(
                    cue_id,
                    f"Comparison: {fact['label'][:36]}",
                    pair,
                    f"Source: {fact['source_name']}",
                )
            )

        segments.append(
            {
                "segment_id": seg_id,
                "role": "data_breakdown",
                "chapter_title": f"Metric {idx}: {_clean_title(fact['label'], 32)}",
                "text": (
                    f"Indicator number {idx} focuses on {fact['label'].lower()}, reported at "
                    f"{fact['value']} measured in {fact['unit']} by {fact['source_name']}. "
                    f"Evaluating this value requires checking three details: whether the unit "
                    f"captures a rate or an absolute total, how the observation window is bounded, "
                    f"and whether the underlying reporting method changed across periods. "
                    f"Keeping those three checks attached to {fact['value']} prevents false comparisons."
                ),
                "fact_ids": [fact["fact_id"]],
                "visual_cue_id": cue_id,
            }
        )

    meth_cue_id = f"C{len(cues) + 1}"
    cues.append(
        _build_card_cue(
            meth_cue_id,
            "html_card",
            "METHODOLOGY & LIMITS",
            "What These Numbers Cannot Claim Alone",
            "LIMITS",
            "Correlations, sample definitions, and revision lags matter before extrapolating future trends.",
            source_names,
        )
    )
    segments.append(
        {
            "segment_id": f"S{len(segments) + 1}",
            "role": "methodology_note",
            "chapter_title": "Methodology & Caveats",
            "text": (
                f"Every empirical summary carries boundaries. First, public summaries condense "
                f"larger technical methodologies, so reviewing the linked primary page from "
                f"{source_names} is essential before citing confidence intervals or policy impact. "
                f"Second, a snapshot value such as {f0['value']} cannot distinguish a temporary spike "
                f"from a structural shift without multi-period series. Third, unit conversions between "
                f"percentages and absolute counts frequently distort public debate."
            ),
            "fact_ids": [f0["fact_id"]],
            "visual_cue_id": meth_cue_id,
        }
    )

    out_cue_id = f"C{len(cues) + 1}"
    cues.append(
        _build_card_cue(
            out_cue_id,
            "ken_burns",
            "DECISION CHECKLIST",
            "Three Metrics to Track Next",
            f"{len(facts)} CITED",
            "Follow primary source updates, methodological notes, and unit consistency.",
            source_names,
        )
    )
    segments.append(
        {
            "segment_id": f"S{len(segments) + 1}",
            "role": "takeaways",
            "chapter_title": "What to Watch Next",
            "text": (
                f"To summarize {short_topic}: start from {f0['value']} as the reference anchor, "
                f"cross-verify all {len(facts)} cited measurements with their exact units, "
                f"and monitor future releases from {source_names} for revisions. "
                f"All primary URLs and structured citations appear in the video description below."
            ),
            "fact_ids": [f["fact_id"] for f in facts],
            "visual_cue_id": out_cue_id,
        }
    )

    seo_title = _clean_title(f"{short_topic} — Data Breakdown ({f0['value']})", 98)
    source_lines = "\n".join(
        f"- {s['source_name']}: {s['source_url']} ({s['published_at'][:10]})"
        for s in sources[:6]
    )
    disclosure = config.LOCALES_CONFIG["en"]["synthetic_disclosure"]
    description = (
        f"Data-driven briefing on {topic}.\n\n"
        f"Key figures cited:\n"
        + "\n".join(f"- {f['label']}: {f['value']} ({f['source_name']})" for f in facts)
        + f"\n\nSources referenced:\n{source_lines}\n\n"
        f"{disclosure}\n\n"
        "#DataScience #Science #Technology #Research"
    )
    tags = list(
        dict.fromkeys(
            ["data analysis", "science", "technology", "research", candidate.get("domain_hint", "tech")]
            + [t for t in candidate.get("tokens", [])[:7] if len(t) <= 22]
        )
    )[:15]

    return _wrap_episode(
        episode_id=episode_id,
        format_name="long_16_9",
        topic=topic,
        cluster_hash=candidate["cluster_hash"],
        reserved_for_longform=True,
        is_teaser=False,
        cooldown_until=candidate["cooldown_until"],
        now_str=now_str,
        facts=facts,
        segments=segments,
        cues=cues,
        seo_title=seo_title,
        description=description,
        tags=tags,
    )


def _wrap_episode(
    *,
    episode_id: str,
    format_name: str,
    topic: str,
    cluster_hash: str,
    reserved_for_longform: bool,
    is_teaser: bool,
    cooldown_until: str,
    now_str: str,
    facts: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    cues: list[dict[str, Any]],
    seo_title: str,
    description: str,
    tags: list[str],
) -> dict[str, Any]:
    locales: dict[str, Any] = {}
    for code, cfg in config.LOCALES_CONFIG.items():
        if code == "en":
            locales[code] = {
                "enabled": True,
                "status": "active",
                "voice_override": None,
                "translated_title": seo_title,
                "translated_description": description,
                "youtube_channel_env_prefix": cfg["youtube_channel_env_prefix"],
            }
        else:
            locales[code] = {
                "enabled": False,
                "status": "reserved",
                "voice_override": None,
                "translated_title": None,
                "translated_description": None,
                "youtube_channel_env_prefix": cfg["youtube_channel_env_prefix"],
            }

    return {
        "schema_version": "1.0",
        "episode_id": episode_id,
        "format": format_name,
        "topic": topic[:180],
        "cluster_hash": cluster_hash,
        "reserved_for_longform": reserved_for_longform,
        "is_teaser_for_longform": is_teaser,
        "cooldown_until": cooldown_until,
        "created_at": now_str,
        "facts": facts,
        "narration_segments": segments,
        "visual_cues": cues,
        "seo": {
            "title": seo_title,
            "description": description,
            "tags": tags,
            "chapters": [{"timestamp": "00:00", "title": segments[0]["chapter_title"]}],
            "language": "en",
        },
        "locales": locales,
    }


def _ngram_overlap(generated_text: str, source_snippets: list[str], n: int = 6) -> float:
    if not source_snippets:
        return 0.0
    gen_words = re.findall(r"[a-z0-9]+", generated_text.lower())
    if len(gen_words) < n:
        return 0.0
    gen_ngrams = {tuple(gen_words[i : i + n]) for i in range(len(gen_words) - n + 1)}
    src_ngrams: set[tuple[str, ...]] = set()
    for snippet in source_snippets:
        sw = re.findall(r"[a-z0-9]+", snippet.lower())
        for i in range(max(0, len(sw) - n + 1)):
            src_ngrams.add(tuple(sw[i : i + n]))
    if not src_ngrams or not gen_ngrams:
        return 0.0
    return len(gen_ngrams & src_ngrams) / len(gen_ngrams)


def lint_episode(episode: dict[str, Any], candidate: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    schema = json.loads(config.EPISODE_SCHEMA_PATH.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=episode, schema=schema)
    except jsonschema.ValidationError as exc:
        errors.append(f"Schema validation failed: {exc.message}")
        return errors

    profile = config.VIDEO_PROFILES[episode["format"]]
    full_text = " ".join(seg["text"] for seg in episode["narration_segments"])
    lower_text = full_text.lower()
    word_count = len(full_text.split())

    if not (profile.min_words <= word_count <= profile.max_words):
        errors.append(
            f"Word count {word_count} outside bounds [{profile.min_words}, {profile.max_words}] for {episode['format']}."
        )

    for phrase in SLOP_PHRASES:
        if phrase in lower_text:
            errors.append(f"Banned AI-slop phrase detected: {phrase!r}")

    if not re.search(r"\d", full_text):
        errors.append("Narration must cite at least one concrete numeric figure.")

    if not UNIT_PATTERN.search(full_text):
        errors.append("Narration must include at least one explicit unit or scale.")

    source_names = {f["source_name"].lower() for f in episode["facts"]}
    if not any(name in lower_text for name in source_names):
        errors.append("Narration must explicitly attribute at least one source name.")

    cue_ids = {c["cue_id"] for c in episode["visual_cues"]}
    for seg in episode["narration_segments"]:
        if seg["visual_cue_id"] not in cue_ids:
            errors.append(f"Segment {seg['segment_id']} references missing cue {seg['visual_cue_id']}.")

    overlap = _ngram_overlap(full_text, candidate.get("raw_snippets", []), n=6)
    if overlap > config.MAX_NGRAM_COPY_OVERLAP:
        errors.append(f"Excessive 6-gram overlap with raw source text ({overlap:.2f}).")

    if episode["format"] == "short_9_16":
        hook = episode["narration_segments"][0]["text"]
        close = episode["narration_segments"][-1]["text"]
        if len(hook.split()) > 24:
            errors.append("Short hook exceeds 24 words.")
        if "?" not in hook and not re.search(r"\d", hook):
            errors.append("Short hook must contain a numeric anchor or direct question.")
        hook_tokens = set(tokenize(hook))
        close_tokens = set(tokenize(close))
        if not (hook_tokens & close_tokens):
            errors.append("Short closing segment must loop back to at least one hook keyword.")

    if episode.get("is_teaser_for_longform", False):
        combined_surface = f"{episode['seo']['title']} {full_text}".lower()
        for num in candidate.get("forbidden_numbers", []):
            num_str = str(num).strip().lower()
            if num_str and num_str not in {f["value"].lower() for f in episode["facts"]} and num_str in combined_surface:
                errors.append(f"Teaser Short spoiled reserved long-form figure: {num!r}")
        for key in ("forbidden_hook", "forbidden_thesis"):
            reserved_line = str(candidate.get(key, "")).strip().lower()
            if reserved_line and reserved_line in combined_surface:
                errors.append(f"Teaser Short leaked reserved {key}.")

    return errors


def build_and_validate_episode(candidate: dict[str, Any], format_name: str) -> dict[str, Any]:
    now_dt = utc_now()
    tag = "short" if format_name == "short_9_16" else "long"
    episode_id = f"{tag}_{now_dt.strftime('%Y%m%d')}_{candidate['cluster_hash'][:8]}"
    now_str = iso_utc(now_dt)

    if format_name == "short_9_16":
        episode = _build_short_episode(candidate, episode_id, now_str)
    else:
        episode = _build_long_episode(candidate, episode_id, now_str)

    lint_errors = lint_episode(episode, candidate)
    if lint_errors:
        raise ValueError("Episode linter failed:\n- " + "\n- ".join(lint_errors))
    return episode
