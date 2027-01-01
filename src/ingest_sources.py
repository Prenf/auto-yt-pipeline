from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import feedparser
import requests

import config
import config_bytefolk_ext as bf_ext
import config_bytefolk_ext_v2 as bf_ext2

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
NUM_FACT_RE = re.compile(r"\b(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(%|percent|million|billion|thousand|gw|twh|mw|km|years|days|hours|people|ms|hz)?\b", re.IGNORECASE)

STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "into", "over", "after",
    "before", "about", "when", "where", "which", "while", "how", "why", "what",
    "are", "was", "were", "have", "has", "had", "will", "would", "could", "should",
    "been", "being", "their", "there", "these", "those", "than", "then", "also",
    "only", "more", "most", "some", "such", "very", "just", "data", "new", "report",
})

# Candidati dimostrativi usati SOLO se --allow-seed-fallback e attivo e non arrivano feed RSS.
SEED_FALLBACK_CANDIDATES: list[dict[str, Any]] = [
    {
        "topic": "Birthday Paradox Sample Thresholds",
        "tokens": ["birthday", "paradox", "probability", "sample", "odds"],
        "sources": [{"name": "Our World in Data", "url": "https://ourworldindata.org/"}],
        "facts": [
            {
                "fact_id": "F1",
                "statement": "In a uniform calendar model without leap days, 23 people produce roughly a 50% shared-birthday probability.",
                "value": "50%",
                "unit": "%",
                "source_name": "Our World in Data",
                "source_url": "https://ourworldindata.org/",
                "date": None,
            },
            {
                "fact_id": "F2",
                "statement": "The threshold relies on comparing all pairs formed inside a group of 23 people.",
                "value": "23",
                "unit": "people",
                "source_name": "Our World in Data",
                "source_url": "https://ourworldindata.org/",
                "date": None,
            },
        ],
        "is_teaser_for_longform": False,
        "forbidden_numbers": [],
    },
    {
        "topic": "Standard Time Zones and UTC Coordination",
        "tokens": ["standard", "utc", "protocol", "time", "zone", "infrastructure"],
        "sources": [{"name": "NASA", "url": "https://www.nasa.gov/"}],
        "facts": [
            {
                "fact_id": "F1",
                "statement": "Global civil time coordination anchors around 24 hourly reference offsets linked to UTC.",
                "value": "24",
                "unit": "hours",
                "source_name": "NASA",
                "source_url": "https://www.nasa.gov/",
                "date": None,
            },
        ],
        "is_teaser_for_longform": False,
        "forbidden_numbers": [],
    },
    {
        "topic": "Deep Space Telemetry Signal Delays",
        "tokens": ["space", "satellite", "nasa", "esa", "orbit", "signal", "telemetry"],
        "sources": [
            {"name": "NASA", "url": "https://www.nasa.gov/"},
            {"name": "ESA", "url": "https://www.esa.int/"},
        ],
        "facts": [
            {
                "fact_id": "F1",
                "statement": "Radio telemetry travels at roughly 300,000 km per second across interplanetary links.",
                "value": "300,000",
                "unit": "km",
                "source_name": "ESA",
                "source_url": "https://www.esa.int/",
                "date": None,
            },
        ],
        "is_teaser_for_longform": False,
        "forbidden_numbers": [],
    },
    {
        "topic": "Grid Energy Storage Capacity Baselines",
        "tokens": ["energy", "grid", "battery", "solar", "power", "infrastructure"],
        "sources": [{"name": "Our World in Data", "url": "https://ourworldindata.org/"}],
        "facts": [
            {
                "fact_id": "F1",
                "statement": "Balancing daily load curves often requires shifting 40% of peak output into later hours.",
                "value": "40%",
                "unit": "%",
                "source_name": "Our World in Data",
                "source_url": "https://ourworldindata.org/",
                "date": None,
            },
        ],
        "is_teaser_for_longform": False,
        "forbidden_numbers": [],
    },
]


def tokenize(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for tok in TOKEN_RE.findall((text or "").lower()):
        if tok in STOPWORDS or tok.isdigit() or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
    return out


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


def _compute_cluster_hash(topic: str, tokens: list[str]) -> str:
    key = "|".join(sorted(tokens[:8])) if tokens else (topic or "").strip().lower()
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def load_seen_state(path: Path | None = None) -> dict[str, Any]:
    target = path or config.SEEN_TOPICS_PATH
    if not target.exists():
        return {"schema_version": "1.0", "updated_at_utc": None, "topics": []}
    return json.loads(target.read_text(encoding="utf-8"))


def save_seen_state(state: dict[str, Any], path: Path | None = None) -> None:
    target = path or config.SEEN_TOPICS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at_utc"] = _iso_utc(_utc_now())
    target.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def record_published_topic(
    *,
    episode: dict[str, Any],
    tokens: list[str],
    video_id: str | None = None,
    topic_pool: str | None = None,
) -> None:
    state = load_seen_state()
    entry: dict[str, Any] = {
        "cluster_hash": episode["cluster_hash"],
        "topic": episode["topic"],
        "tokens": tokens[:16],
        "format": episode["format"],
        "published_at_utc": _iso_utc(_utc_now()),
        "video_id": video_id,
    }
    if topic_pool:
        entry["topic_pool"] = topic_pool
    state.setdefault("topics", []).append(entry)
    state["topics"] = state["topics"][-400:]
    save_seen_state(state)


def load_longform_queue(path: Path | None = None) -> dict[str, Any]:
    target = path or config.LONGFORM_QUEUE_PATH
    if not target.exists():
        return {"schema_version": "1.0", "updated_at_utc": None, "queue": []}
    return json.loads(target.read_text(encoding="utf-8"))


def save_longform_queue(queue_state: dict[str, Any], path: Path | None = None) -> None:
    target = path or config.LONGFORM_QUEUE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    queue_state["updated_at_utc"] = _iso_utc(_utc_now())
    target.write_text(json.dumps(queue_state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def enqueue_longform_topic(candidate: dict[str, Any]) -> None:
    qstate = load_longform_queue()
    chash = candidate.get("cluster_hash")
    if any(item.get("cluster_hash") == chash for item in qstate.get("queue", [])):
        return
    item = dict(candidate)
    item["queued_at_utc"] = _iso_utc(_utc_now())
    item["embargo_until_utc"] = _iso_utc(_utc_now() + timedelta(days=config.TEASER_EMBARGO_DAYS))
    qstate.setdefault("queue", []).append(item)
    save_longform_queue(qstate)


def _is_on_cooldown(chash: str, tokens: list[str], seen_state: dict[str, Any], now: datetime) -> bool:
    cutoff = now - timedelta(days=config.SAME_TOPIC_COOLDOWN_DAYS)
    tok_set = set(tokens)
    for entry in seen_state.get("topics", []):
        pub_dt = _parse_iso(entry.get("published_at_utc"))
        if pub_dt is None or pub_dt < cutoff:
            continue
        if entry.get("cluster_hash") == chash:
            return True
        prev_toks = set(entry.get("tokens", []))
        if tok_set and prev_toks:
            overlap = len(tok_set & prev_toks) / max(1, min(len(tok_set), len(prev_toks)))
            if overlap >= 0.70:
                return True
    return False


def _load_configured_feeds() -> list[dict[str, str]]:
    raw = os.getenv("SOURCE_FEEDS_JSON", "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [
                {"name": str(item["name"]).strip(), "url": str(item["url"]).strip()}
                for item in parsed
                if isinstance(item, dict) and item.get("name") and item.get("url")
            ]
    except Exception as exc:
        logger.warning("Invalid SOURCE_FEEDS_JSON (%s); ignoring feeds.", exc)
    return []


def _extract_facts_from_entry(title: str, summary: str, source_name: str, source_url: str) -> list[dict[str, Any]]:
    plain = re.sub(r"<[^>]+>", " ", f"{title}. {summary or ''}")
    plain = re.sub(r"\s+", " ", plain).strip()
    facts: list[dict[str, Any]] = []
    seen_vals: set[str] = set()

    for match in NUM_FACT_RE.finditer(plain):
        num = match.group(1)
        raw_unit = (match.group(2) or "").strip()
        if num in seen_vals:
            continue
        # Evita numeri isolati senza contesto come anni casuali brevi non significativi se non accompagnati
        unit_norm = "%" if raw_unit in {"%", "percent"} else (raw_unit.lower() if raw_unit else "count")
        val = f"{num}%" if unit_norm == "%" else num
        start = max(0, match.start() - 60)
        end = min(len(plain), match.end() + 70)
        stmt = plain[start:end].strip()
        facts.append({
            "fact_id": f"F{len(facts) + 1}",
            "statement": stmt,
            "value": val,
            "unit": unit_norm,
            "source_name": source_name,
            "source_url": source_url,
            "date": None,
        })
        seen_vals.add(num)
        if len(facts) >= 3:
            break
    return facts


def _fetch_live_clusters() -> list[dict[str, Any]]:
    feeds = _load_configured_feeds()
    if not feeds:
        return []
    clusters: list[dict[str, Any]] = []
    headers = {"User-Agent": "BytefolkPipeline/1.0 (+https://github.com)"}

    for feed in feeds:
        name, url = feed["name"], feed["url"]
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
        except Exception as exc:
            logger.warning("Feed fetch failed for %s (%s): %s", name, url, exc)
            continue

        for entry in getattr(parsed, "entries", [])[:12]:
            title = str(entry.get("title") or "").strip()
            link = str(entry.get("link") or url).strip()
            summary = str(entry.get("summary") or entry.get("description") or "").strip()
            if len(title) < 8:
                continue
            facts = _extract_facts_from_entry(title, summary, name, link)
            if not facts:
                continue
            tokens = tokenize(f"{title} {summary[:220]}")
            chash = _compute_cluster_hash(title, tokens)
            clusters.append({
                "cluster_hash": chash,
                "topic": title[:90],
                "tokens": tokens,
                "sources": [{"name": name, "url": link}],
                "facts": facts,
                "is_teaser_for_longform": False,
                "forbidden_numbers": [],
            })
    return clusters


def _normalize_seed_clusters() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in SEED_FALLBACK_CANDIDATES:
        cloned = json.loads(json.dumps(item))
        cloned["cluster_hash"] = _compute_cluster_hash(cloned["topic"], cloned["tokens"])
        cloned["is_seed_fallback"] = True
        out.append(cloned)
    return out


def select_candidate(format_name: str, *, allow_seed_fallback: bool = False) -> dict[str, Any]:
    now = _utc_now()
    seen_state = load_seen_state()

    # Per i long-form, controlla prima se esiste un elemento maturo in longform_queue.json
    if format_name == "long_16_9":
        qstate = load_longform_queue()
        remaining: list[dict[str, Any]] = []
        picked: dict[str, Any] | None = None
        for item in qstate.get("queue", []):
            embargo = _parse_iso(item.get("embargo_until_utc"))
            if picked is None and (embargo is None or now >= embargo):
                picked = item
            else:
                remaining.append(item)
        if picked is not None:
            qstate["queue"] = remaining
            save_longform_queue(qstate)
            return picked

    live = _fetch_live_clusters()
    fresh_clusters = [
        c for c in live
        if not _is_on_cooldown(c["cluster_hash"], c.get("tokens", []), seen_state, now)
    ]

    if not fresh_clusters and allow_seed_fallback:
        seeds = _normalize_seed_clusters()
        fresh_clusters = [
            c for c in seeds
            if not _is_on_cooldown(c["cluster_hash"], c.get("tokens", []), seen_state, now)
        ] or seeds

    if not fresh_clusters:
        raise RuntimeError(
            "No eligible topics found. Configure SOURCE_FEEDS_JSON or pass --allow-seed-fallback for testing."
        )

    # Patch 2 (4B) wrapper se attivo; altrimenti Patch 1 re-ranker bilanciato
    if bf_ext2.ENABLE_ANALYTICS_LOOP and fresh_clusters:
        from src.bytefolk_analytics_loop import apply_tuning_weights_to_candidates
        fresh_clusters = apply_tuning_weights_to_candidates(fresh_clusters, seen_state)
    elif bf_ext.ENABLE_TOPIC_EXPANSION and fresh_clusters:
        from src.bytefolk_topics import rerank_candidates_balanced
        fresh_clusters = rerank_candidates_balanced(fresh_clusters, seen_state)

    return fresh_clusters[0]
