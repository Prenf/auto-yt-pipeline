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
