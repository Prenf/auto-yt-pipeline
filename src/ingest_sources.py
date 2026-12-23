from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import requests

import config

logger = logging.getLogger(__name__)

USER_AGENT = "ZeroTouchSciencePipeline/1.0 (+public-rss-aggregator)"

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "under",
    "about", "after", "before", "their", "there", "these", "those", "have", "has",
    "had", "will", "would", "could", "should", "been", "being", "more", "most",
    "some", "such", "than", "then", "them", "they", "what", "when", "where", "which",
    "while", "how", "why", "who", "our", "your", "new", "data", "report", "study",
    "shows", "show", "using", "based", "says", "said", "year", "years", "world",
    "read", "article", "explore", "chart", "charts", "here", "one", "two", "can",
}

FACT_PATTERN = re.compile(
    r"(?P<prefix>\b[A-Za-z][A-Za-z0-9\-/]{2,}(?:\s+[A-Za-z][A-Za-z0-9\-/]{2,}){0,2}\s+)?"
    r"(?P<num>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"\s*(?P<unit>%|percent|percentage\s+points?|million|billion|trillion|thousand|"
    r"GW|MW|TW|TWh|GWh|MWh|kWh|FLOPs?|TB|GB|MB|GHz|MHz|nm|km|kg|ms|°C|centuries|decades|years|times|x)?",
    re.IGNORECASE,
)

YEAR_ONLY_RE = re.compile(r"^(1[5-9]\d{2}|20[0-3]\d)$")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(value: str) -> datetime | None:
    if not value:
        return None
    try:
        cleaned = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_seen_topics() -> dict[str, Any]:
    if not config.SEEN_TOPICS_PATH.exists():
        return {"version": 1, "topics": []}
    data = json.loads(config.SEEN_TOPICS_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "topics" not in data:
        return {"version": 1, "topics": []}
    return data


def save_seen_topics(state: dict[str, Any]) -> None:
    _atomic_write_json(config.SEEN_TOPICS_PATH, state)


def load_longform_queue() -> dict[str, Any]:
    if not config.LONGFORM_QUEUE_PATH.exists():
        return {"version": 1, "queue": []}
    data = json.loads(config.LONGFORM_QUEUE_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "queue" not in data:
        return {"version": 1, "queue": []}
    return data


def save_longform_queue(state: dict[str, Any]) -> None:
    _atomic_write_json(config.LONGFORM_QUEUE_PATH, state)


def strip_html(text: str) -> str:
    unescaped = html.unescape(text or "")
    cleaned = re.sub(r"<[^>]+>", " ", unescaped)
    return re.sub(r"\s+", " ", cleaned).strip()


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    seen: set[str] = set()
    tokens: list[str] = []
    for w in words:
        if w in STOPWORDS or w.isdigit():
            continue
        if w not in seen:
            seen.add(w)
            tokens.append(w)
    return tokens


def compute_cluster_hash(tokens: list[str]) -> str:
    core = "|".join(sorted(tokens)[:10]) or "general-science"
    return hashlib.sha256(core.encode("utf-8")).hexdigest()[:16]


def jaccard_similarity(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _tag_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _http_get_with_retry(url: str, max_attempts: int = 3) -> requests.Response | None:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/atom+xml,application/rss+xml,text/xml,text/html"}
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            if resp.status_code in {401, 403}:
                logger.warning("Skipping protected/forbidden URL (%s): %s", resp.status_code, url)
                return None
            if resp.status_code == 404:
                logger.warning("Feed URL returned 404: %s", url)
                return None
            if resp.status_code == 429 or resp.status_code >= 500:
                logger.warning("Transient HTTP %s for %s (attempt %d)", resp.status_code, url, attempt)
                time.sleep(attempt * 2)
                continue
            resp.raise_for_status()
            return resp
        except requests.RequestException as exc:
            logger.warning("HTTP error on %s (attempt %d): %s", url, attempt, exc)
            time.sleep(attempt * 2)
    return None


class _MetaExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}
        self._in_title = False
        self.title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag.lower() == "title":
            self._in_title = True
        elif tag.lower() == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "").strip()
            if key in {"og:title", "og:description", "description"} and content:
                self.meta[key] = content

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)


def parse_feed_xml(xml_text: str, source_name: str, domain_hint: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("XML parse failed for %s: %s", source_name, exc)
        return items

    for elem in root.iter():
        lname = _tag_local(elem.tag)
        if lname not in {"item", "entry"}:
            continue
        title = ""
        summary = ""
        link = ""
        published = ""
        for child in elem:
            cname = _tag_local(child.tag)
            if cname == "title" and child.text:
                title = strip_html(child.text)
            elif cname in {"description", "summary", "content"} and child.text and not summary:
                summary = strip_html(child.text)[:900]
            elif cname == "link":
                href = child.attrib.get("href", "").strip()
                if href and (not link or child.attrib.get("rel", "alternate") == "alternate"):
                    link = href
                elif child.text and child.text.strip().startswith("http"):
                    link = child.text.strip()
            elif cname in {"pubdate", "published", "updated"} and child.text and not published:
                published = child.text.strip()

        if title and link:
            items.append(
                {
                    "source_name": source_name,
                    "source_url": link,
                    "title": title[:180],
                    "summary": summary,
                    "published_at": published or iso_utc(utc_now()),
                    "domain_hint": domain_hint,
                }
            )
        if len(items) >= 15:
            break
    return items


def fetch_public_meta_fallback(url: str, source_name: str, domain_hint: str) -> list[dict[str, Any]]:
    resp = _http_get_with_retry(url, max_attempts=2)
    if resp is None:
        return []
    parser = _MetaExtractor()
    parser.feed(resp.text[:80000])
    title = strip_html(parser.meta.get("og:title") or " ".join(parser.title_parts))
    summary = strip_html(parser.meta.get("og:description") or parser.meta.get("description") or "")
    if not title or not summary:
        return []
    return [
        {
            "source_name": source_name,
            "source_url": url,
            "title": title[:180],
            "summary": summary[:700],
            "published_at": iso_utc(utc_now()),
            "domain_hint": domain_hint,
        }
    ]


def fetch_all_items() -> list[dict[str, Any]]:
    feeds = config.load_source_feeds()
    collected: list[dict[str, Any]] = []
    for feed in feeds:
        resp = _http_get_with_retry(feed["url"])
        parsed: list[dict[str, Any]] = []
        if resp is not None:
            parsed = parse_feed_xml(resp.text, feed["name"], feed.get("domain_hint", "tech"))
        if not parsed and feed.get("fallback_page_url"):
            logger.info("Using public meta fallback for %s", feed["name"])
            parsed = fetch_public_meta_fallback(
                feed["fallback_page_url"], feed["name"], feed.get("domain_hint", "tech")
            )
        logger.info("Fetched %d items from %s", len(parsed), feed["name"])
        collected.extend(parsed)
    return collected


def extract_facts_from_item(item: dict[str, Any], start_idx: int = 1) -> list[dict[str, Any]]:
    combined = f"{item['title']}. {item['summary']}"
    facts: list[dict[str, Any]] = []
    seen_values: set[str] = set()

    for match in FACT_PATTERN.finditer(combined):
        raw_num = match.group("num").replace(",", "")
        unit = (match.group("unit") or "").strip()
        prefix = (match.group("prefix") or "").strip(" .,;:")
        if not unit and YEAR_ONLY_RE.match(raw_num):
            continue
        if not unit and len(raw_num) < 2:
            continue
        try:
            num_val = float(raw_num)
        except ValueError:
            continue
        value_display = f"{match.group('num')}{('%' if unit == '%' else (' ' + unit if unit else ''))}".strip()
        if value_display.lower() in seen_values:
            continue
        seen_values.add(value_display.lower())

        # Extract a concise, non-verbatim metric label (max 5 words).
        label_words = [w for w in re.findall(r"[A-Za-z0-9\-]+", prefix) if w.lower() not in STOPWORDS][-4:]
        label = " ".join(label_words).strip() or item["title"].split()[:4]
        if isinstance(label, list):
            label = " ".join(label)
        label = (label[:1].upper() + label[1:])[:80] if label else "Reported figure"

        facts.append(
            {
                "fact_id": f"F{start_idx + len(facts)}",
                "label": label,
                "value": value_display,
                "unit": unit or "count",
                "numeric_value": num_val,
                "source_name": item["source_name"],
                "source_url": item["source_url"],
                "published_at": item["published_at"],
            }
        )
        if len(facts) >= 5:
            break

    return facts


def _verified_notebook_seed_candidates() -> list[dict[str, Any]]:
    """Offline smoke-test fallback using ONLY facts directly visible in notebook source [9]."""
    now = iso_utc(utc_now())
    return [
        {
            "cluster_hash": compute_cluster_hash(tokenize("united kingdom net migration centuries passenger records")),
            "topic": "Five Centuries of Migration to and from the United Kingdom",
            "tokens": tokenize("united kingdom net migration centuries passenger records historical outflow visas"),
            "domain_hint": "data",
            "sources": [
                {
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/data-insights/five-centuries-of-migration-to-and-from-the-united-kingdom",
                    "published_at": "2026-12-04",
                    "title": "Five centuries of migration to and from the United Kingdom",
                    "summary": "",
                }
            ],
            "facts": [
                {
                    "fact_id": "F1",
                    "label": "Late 1800s annual net outflow",
                    "value": "1%",
                    "unit": "%",
                    "numeric_value": 1.0,
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/data-insights/five-centuries-of-migration-to-and-from-the-united-kingdom",
                    "published_at": "2026-12-04",
                },
                {
                    "fact_id": "F2",
                    "label": "Net migration peak in 2022 and 2023",
                    "value": "1%",
                    "unit": "%",
                    "numeric_value": 1.0,
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/data-insights/five-centuries-of-migration-to-and-from-the-united-kingdom",
                    "published_at": "2026-12-04",
                },
                {
                    "fact_id": "F3",
                    "label": "Post-peak drop in net migration",
                    "value": "80%",
                    "unit": "%",
                    "numeric_value": 80.0,
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/data-insights/five-centuries-of-migration-to-and-from-the-united-kingdom",
                    "published_at": "2026-12-04",
                },
                {
                    "fact_id": "F4",
                    "label": "Historical record span reconstructed",
                    "value": "5 centuries",
                    "unit": "centuries",
                    "numeric_value": 5.0,
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/data-insights/five-centuries-of-migration-to-and-from-the-united-kingdom",
                    "published_at": "2026-12-04",
                },
            ],
            "raw_snippets": [],
            "origin": "notebook_verified_seed",
            "fetched_at": now,
        },
        {
            "cluster_hash": compute_cluster_hash(tokenize("extreme poverty historical progress two centuries")),
            "topic": "Long-Run Decline in Global Extreme Poverty",
            "tokens": tokenize("extreme poverty historical progress societies economic growth"),
            "domain_hint": "data",
            "sources": [
                {
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/extreme-poverty-in-brief",
                    "published_at": now,
                    "title": "Extreme poverty in brief",
                    "summary": "",
                }
            ],
            "facts": [
                {
                    "fact_id": "F1",
                    "label": "Time window of shift",
                    "value": "2 centuries",
                    "unit": "centuries",
                    "numeric_value": 2.0,
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/extreme-poverty-in-brief",
                    "published_at": now,
                },
                {
                    "fact_id": "F2",
                    "label": "Primary school children out of school",
                    "value": "60 million",
                    "unit": "million",
                    "numeric_value": 60.0,
                    "source_name": "Our World in Data",
                    "source_url": "https://ourworldindata.org/children-not-in-school",
                    "published_at": now,
                },
            ],
            "raw_snippets": [],
            "origin": "notebook_verified_seed",
            "fetched_at": now,
        },
    ]


def build_clusters(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clusters: list[dict[str, Any]] = []
    for item in items:
        item_tokens = tokenize(f"{item['title']} {item['summary']}")
        if not item_tokens:
            continue
        facts = extract_facts_from_item(item, start_idx=1)
        if not facts:
            continue

        matched_cluster: dict[str, Any] | None = None
        for cluster in clusters:
            if jaccard_similarity(item_tokens, cluster["tokens"]) >= config.CLUSTER_SIMILARITY_THRESHOLD:
                matched_cluster = cluster
                break

        if matched_cluster is None:
            clusters.append(
                {
                    "cluster_hash": compute_cluster_hash(item_tokens),
                    "topic": item["title"],
                    "tokens": item_tokens,
                    "domain_hint": item.get("domain_hint", "tech"),
                    "sources": [
                        {
                            "source_name": item["source_name"],
                            "source_url": item["source_url"],
                            "published_at": item["published_at"],
                            "title": item["title"],
                        }
                    ],
                    "facts": facts,
                    "raw_snippets": [f"{item['title']} {item['summary']}"],
                    "origin": "live_feed",
                }
            )
        else:
            existing_urls = {s["source_url"] for s in matched_cluster["sources"]}
            if item["source_url"] not in existing_urls:
                matched_cluster["sources"].append(
                    {
                        "source_name": item["source_name"],
                        "source_url": item["source_url"],
                        "published_at": item["published_at"],
                        "title": item["title"],
                    }
                )
            existing_vals = {f["value"].lower() for f in matched_cluster["facts"]}
            next_idx = len(matched_cluster["facts"]) + 1
            for fact in facts:
                if fact["value"].lower() not in existing_vals and len(matched_cluster["facts"]) < 8:
                    fact["fact_id"] = f"F{next_idx}"
                    next_idx += 1
                    matched_cluster["facts"].append(fact)
                    existing_vals.add(fact["value"].lower())
            merged_tokens = list(dict.fromkeys(matched_cluster["tokens"] + item_tokens))
            matched_cluster["tokens"] = merged_tokens
            matched_cluster["cluster_hash"] = compute_cluster_hash(merged_tokens)
            matched_cluster["raw_snippets"].append(f"{item['title']} {item['summary']}")

    clusters.sort(key=lambda c: (len(c["sources"]), len(c["facts"])), reverse=True)
    return clusters


def _is_on_cooldown(
    cluster_hash: str,
    tokens: list[str],
    seen_state: dict[str, Any],
    now: datetime,
) -> bool:
    for entry in seen_state.get("topics", []):
        cd = parse_iso_utc(str(entry.get("cooldown_until", "")))
        if cd is not None and cd <= now:
            continue
        if entry.get("cluster_hash") == cluster_hash:
            return True
        if jaccard_similarity(tokens, entry.get("tokens", [])) >= config.CLUSTER_SIMILARITY_THRESHOLD:
            return True
    return False


def _match_queue_entry(
    cluster_hash: str,
    tokens: list[str],
    queue_state: dict[str, Any],
) -> dict[str, Any] | None:
    for entry in queue_state.get("queue", []):
        if entry.get("status") != "queued":
            continue
        if entry.get("cluster_hash") == cluster_hash:
            return entry
        if jaccard_similarity(tokens, entry.get("tokens", [])) >= config.CLUSTER_SIMILARITY_THRESHOLD:
            return entry
    return None


def _is_longform_worthy(cluster: dict[str, Any]) -> bool:
    distinct_sources = len({s["source_name"] for s in cluster.get("sources", [])})
    return (
        distinct_sources >= config.LONGFORM_MIN_SOURCES
        or len(cluster.get("facts", [])) >= config.LONGFORM_MIN_FACTS
    )


def _enqueue_for_longform(
    cluster: dict[str, Any],
    queue_state: dict[str, Any],
    now: datetime,
) -> bool:
    if _match_queue_entry(cluster["cluster_hash"], cluster["tokens"], queue_state) is not None:
        return False
    facts = cluster["facts"]
    primary_fact = facts[0]
    reserved_numbers = [f["value"] for f in facts[:2]]
    entry = {
        "cluster_hash": cluster["cluster_hash"],
        "topic": cluster["topic"],
        "tokens": cluster["tokens"][:25],
        "domain_hint": cluster.get("domain_hint", "data"),
        "sources": cluster["sources"],
        "facts": facts,
        "raw_snippets": cluster.get("raw_snippets", []),
        "reserved_hook": f"Why {primary_fact['value']} matters in {cluster['topic']}",
        "reserved_thesis": f"Full breakdown of {cluster['topic']} across {len(facts)} verified figures",
        "reserved_key_numbers": reserved_numbers,
        "status": "queued",
        "queued_at": iso_utc(now),
        "cooldown_until": iso_utc(now + timedelta(days=config.LONGFORM_EMBARGO_DAYS)),
        "teaser_short_used": False,
    }
    queue_state.setdefault("queue", []).append(entry)
    return True


def select_episode_candidate(
    mode: str,
    seen_state: dict[str, Any],
    queue_state: dict[str, Any],
    allow_seed_fallback: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any], bool, str]:
    now = utc_now()
    items = fetch_all_items()
    clusters = build_clusters(items)
    if not clusters and allow_seed_fallback:
        logger.warning("No live numeric clusters found; using explicit notebook-verified seed fallback.")
        clusters = _verified_notebook_seed_candidates()

    # Work on a shallow copy of queue entries so we persist changes only on success.
    working_queue = json.loads(json.dumps(queue_state))
    queue_changed = False

    # Filter out topics already seen and still under cooldown.
    fresh_clusters = [
        c for c in clusters if not _is_on_cooldown(c["cluster_hash"], c["tokens"], seen_state, now)
    ]

    # Auto-reserve high-signal multi-source/multi-fact clusters for long-form protection.
    for cluster in fresh_clusters:
        if _is_longform_worthy(cluster) and not _match_queue_entry(
            cluster["cluster_hash"], cluster["tokens"], working_queue
        ):
            if _enqueue_for_longform(cluster, working_queue, now):
                queue_changed = True

    if mode == "long":
        queued_candidates = [
            q for q in working_queue.get("queue", [])
            if q.get("status") == "queued"
            and not _is_on_cooldown(q["cluster_hash"], q.get("tokens", []), seen_state, now)
        ]
        queued_candidates.sort(key=lambda q: (len(q.get("sources", [])), len(q.get("facts", []))), reverse=True)
        if queued_candidates:
            picked = queued_candidates[0]
            candidate = {
                "cluster_hash": picked["cluster_hash"],
                "topic": picked["topic"],
                "tokens": picked.get("tokens", []),
                "domain_hint": picked.get("domain_hint", "data"),
                "sources": picked.get("sources", []),
                "facts": picked.get("facts", []),
                "raw_snippets": picked.get("raw_snippets", []),
                "reserved_for_longform": True,
                "is_teaser_for_longform": False,
                "cooldown_until": iso_utc(now + timedelta(days=config.LONGFORM_COOLDOWN_DAYS)),
                "from_queue": True,
            }
            return candidate, working_queue, queue_changed, "selected_from_longform_queue"

        if fresh_clusters:
            picked = fresh_clusters[0]
            picked_out = dict(picked)
            picked_out["reserved_for_longform"] = True
            picked_out["is_teaser_for_longform"] = False
            picked_out["cooldown_until"] = iso_utc(now + timedelta(days=config.LONGFORM_COOLDOWN_DAYS))
            picked_out["from_queue"] = False
            return picked_out, working_queue, queue_changed, "selected_fresh_longform"

        return None, working_queue, queue_changed, "no_eligible_longform_topic"

    # mode == "short": prioritize topics NOT reserved in the long-form queue.
    unreserved = [
        c for c in fresh_clusters
        if _match_queue_entry(c["cluster_hash"], c["tokens"], working_queue) is None
    ]
    if unreserved:
        picked = unreserved[0]
        picked_out = dict(picked)
        picked_out["reserved_for_longform"] = False
        picked_out["is_teaser_for_longform"] = False
        picked_out["cooldown_until"] = iso_utc(now + timedelta(days=config.SHORT_COOLDOWN_DAYS))
        picked_out["from_queue"] = False
        return picked_out, working_queue, queue_changed, "selected_unreserved_short"

    # If every fresh cluster is embargoed for long-form, permit at most one spoiler-free teaser Short.
    teaser_pool = [
        q for q in working_queue.get("queue", [])
        if q.get("status") == "queued"
        and not q.get("teaser_short_used", False)
        and len(q.get("facts", [])) >= 3
        and not _is_on_cooldown(q["cluster_hash"], q.get("tokens", []), seen_state, now)
    ]
    if teaser_pool:
        q_item = teaser_pool[0]
        safe_facts = q_item["facts"][2:]  # Hold back the top 2 reserved headline numbers!
        candidate = {
            "cluster_hash": q_item["cluster_hash"],
            "topic": q_item["topic"],
            "tokens": q_item.get("tokens", []),
            "domain_hint": q_item.get("domain_hint", "data"),
            "sources": q_item.get("sources", []),
            "facts": safe_facts,
            "raw_snippets": q_item.get("raw_snippets", []),
            "reserved_for_longform": True,
            "is_teaser_for_longform": True,
            "forbidden_numbers": q_item.get("reserved_key_numbers", []),
            "forbidden_hook": q_item.get("reserved_hook", ""),
            "forbidden_thesis": q_item.get("reserved_thesis", ""),
            "cooldown_until": iso_utc(now + timedelta(days=config.SHORT_COOLDOWN_DAYS)),
            "from_queue": True,
        }
        return candidate, working_queue, queue_changed, "selected_spoiler_free_teaser_short"

    return None, working_queue, queue_changed, "no_eligible_short_topic"


def commit_episode_to_state(
    episode: dict[str, Any],
    candidate: dict[str, Any],
    seen_state: dict[str, Any],
    queue_state: dict[str, Any],
    youtube_video_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    now_str = iso_utc(utc_now())
    updated_seen = json.loads(json.dumps(seen_state))
    updated_queue = json.loads(json.dumps(queue_state))

    updated_seen.setdefault("topics", []).append(
        {
            "cluster_hash": episode["cluster_hash"],
            "episode_id": episode["episode_id"],
            "format": episode["format"],
            "locale": config.ACTIVE_LOCALE,
            "topic": episode["topic"],
            "tokens": candidate.get("tokens", tokenize(episode["topic"]))[:25],
            "source_urls": list(dict.fromkeys(f["source_url"] for f in episode["facts"])),
            "published_at": now_str,
            "cooldown_until": episode["cooldown_until"],
            "reserved_for_longform": episode["reserved_for_longform"],
            "is_teaser_for_longform": episode.get("is_teaser_for_longform", False),
            "youtube_video_id": youtube_video_id,
        }
    )

    for entry in updated_queue.get("queue", []):
        if entry.get("cluster_hash") != episode["cluster_hash"]:
            continue
        if episode["format"] == "long_16_9":
            entry["status"] = "published"
            entry["published_at"] = now_str
            entry["cooldown_until"] = episode["cooldown_until"]
        elif episode.get("is_teaser_for_longform", False):
            entry["teaser_short_used"] = True

    return updated_seen, updated_queue
