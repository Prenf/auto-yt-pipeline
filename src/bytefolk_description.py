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
