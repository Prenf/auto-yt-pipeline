from __future__ import annotations

import html
import json
import logging
import textwrap
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

import config
import config_bytefolk_ext as ext

logger = logging.getLogger(__name__)


def load_guest_catalog() -> list[dict[str, Any]]:
    if not ext.GUESTS_CATALOG_PATH.exists():
        return []
    try:
        data = json.loads(ext.GUESTS_CATALOG_PATH.read_text(encoding="utf-8"))
        return list(data.get("guests", [])) if isinstance(data, dict) else []
    except Exception as exc:
        logger.warning("Failed to load guest catalog (%s); continuing with fixed cast only.", exc)
        return []


def select_optional_guest(topic_text: str) -> dict[str, Any] | None:
    lower = (topic_text or "").lower()
    for guest in load_guest_catalog():
        keywords = [str(k).lower() for k in guest.get("trigger_keywords", [])]
        if any(kw and kw in lower for kw in keywords):
            return guest
    return None


def _character_svg(
    spec: dict[str, Any],
    cx: float,
    cy: float,
    scale: float = 1.0,
    expression: str = "neutral",
    silhouette_only: bool = False,
) -> str:
    """Modular geometric/pill character (65%) + crisp ink outline & readable face (23%)."""
    body_col = spec["primary_color"]
    acc_col = spec["accent_color"]
    ink = ext.BRAND_PALETTE["ink_outline"]
    white = ext.BRAND_PALETTE["wordmark_white"]
    stroke_w = 4.2 if not silhouette_only else 2.2

    # Modular facial expressions
    brow_l, brow_r = "M -24 -26 L -8 -26", "M 8 -26 L 24 -26"
    mouth = "M -12 -2 Q 0 6 12 -2"
    if expression == "skeptical":
        brow_l, brow_r = "M -24 -22 L -8 -28", "M 8 -30 L 24 -24"
        mouth = "M -12 2 Q 0 -1 12 -4"
    elif expression == "surprised":
        brow_l, brow_r = "M -24 -32 L -8 -36", "M 8 -36 L 24 -32"
        mouth = "M -7 2 A 7 7 0 1 0 7 2 A 7 7 0 1 0 -7 2"
    elif expression == "focused":
        brow_l, brow_r = "M -24 -24 L -8 -20", "M 8 -20 L 24 -24"
        mouth = "M -10 1 L 10 1"
    elif expression == "warning":
        brow_l, brow_r = "M -24 -20 L -8 -28", "M 8 -28 L 24 -20"
        mouth = "M -12 5 Q 0 -5 12 5"
    elif expression in {"curious", "amused"}:
        brow_l, brow_r = "M -24 -30 L -8 -32", "M 8 -28 L 24 -26"
        mouth = "M -14 -2 Q 0 12 14 -2"

    parts = [f'<g transform="translate({cx:.1f},{cy:.1f}) scale({scale:.3f})">']
    # Legs (short flat cutout style)
    parts.append(
        f'<rect x="-24" y="84" width="16" height="30" rx="8" fill="{acc_col}" stroke="{ink}" stroke-width="{stroke_w}"/>'
        f'<rect x="8" y="84" width="16" height="30" rx="8" fill="{acc_col}" stroke="{ink}" stroke-width="{stroke_w}"/>'
    )
    # Torso pill + head pill (primary geometric look)
    parts.append(
        f'<rect x="-42" y="18" width="84" height="76" rx="34" fill="{body_col}" stroke="{ink}" stroke-width="{stroke_w}"/>'
        f'<rect x="-44" y="-56" width="88" height="78" rx="30" fill="{body_col}" stroke="{ink}" stroke-width="{stroke_w}"/>'
    )

    if not silhouette_only:
        # Eyes + brows + mouth
        parts.append(
            f'<ellipse cx="-16" cy="-14" rx="10" ry="11" fill="{white}" stroke="{ink}" stroke-width="2.5"/>'
            f'<ellipse cx="16" cy="-14" rx="10" ry="11" fill="{white}" stroke="{ink}" stroke-width="2.5"/>'
            f'<circle cx="-14" cy="-14" r="4.2" fill="{ink}"/>'
            f'<circle cx="18" cy="-14" r="4.2" fill="{ink}"/>'
            f'<path d="{brow_l}" stroke="{ink}" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
            f'<path d="{brow_r}" stroke="{ink}" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
            f'<path d="{mouth}" stroke="{ink}" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
        )
        # Distinct cast accessories
        if spec.get("glasses"):
            parts.append(
                f'<circle cx="-16" cy="-14" r="14" fill="none" stroke="{acc_col}" stroke-width="3.6"/>'
                f'<circle cx="16" cy="-14" r="14" fill="none" stroke="{acc_col}" stroke-width="3.6"/>'
                f'<line x1="-2" y1="-14" x2="2" y2="-14" stroke="{acc_col}" stroke-width="3.6"/>'
            )
        if spec.get("headphones"):
            parts.append(
                f'<path d="M -46 -20 C -46 -72, 46 -72, 46 -20" fill="none" stroke="{acc_col}" stroke-width="6.5"/>'
                f'<rect x="-54" y="-26" width="12" height="28" rx="6" fill="{acc_col}" stroke="{ink}" stroke-width="2.5"/>'
                f'<rect x="42" y="-26" width="12" height="28" rx="6" fill="{acc_col}" stroke="{ink}" stroke-width="2.5"/>'
            )
        if spec.get("cap"):
            parts.append(
                f'<path d="M -46 -44 C -46 -74, 46 -74, 46 -44 Z" fill="{acc_col}" stroke="{ink}" stroke-width="3.2"/>'
                f'<rect x="-12" y="-50" width="66" height="10" rx="5" fill="{acc_col}" stroke="{ink}" stroke-width="3"/>'
            )
        # Modular props
        prop = spec.get("prop", "none")
        if prop == "tablet":
            parts.append(
                f'<g transform="translate(38,44) rotate(-8)">'
                f'<rect x="-14" y="-22" width="38" height="48" rx="6" fill="#0F172A" stroke="{ink}" stroke-width="3"/>'
                f'<rect x="-8" y="-14" width="26" height="30" rx="3" fill="{ext.BRAND_PALETTE["mascot_teal"]}" opacity="0.85"/>'
                f'<rect x="-4" y="-4" width="5" height="16" fill="{ext.BRAND_PALETTE["accent_amber"]}"/>'
                f'<rect x="4" y="-10" width="5" height="22" fill="{white}"/>'
                f'<rect x="12" y="0" width="5" height="12" fill="{ext.BRAND_PALETTE["accent_amber"]}"/>'
                f'</g>'
            )
        elif prop == "clipboard":
            parts.append(
                f'<g transform="translate(38,42) rotate(6)">'
                f'<rect x="-16" y="-24" width="36" height="50" rx="5" fill="#E2E8F0" stroke="{ink}" stroke-width="3"/>'
                f'<rect x="-8" y="-30" width="20" height="10" rx="3" fill="{acc_col}" stroke="{ink}" stroke-width="2.5"/>'
                f'<line x1="-8" y1="-8" x2="12" y2="-8" stroke="#475569" stroke-width="3"/>'
                f'<line x1="-8" y1="2" x2="12" y2="2" stroke="#475569" stroke-width="3"/>'
                f'<line x1="-8" y1="12" x2="6" y2="12" stroke="#475569" stroke-width="3"/>'
                f'</g>'
            )
        elif prop == "gesture_up":
            parts.append(
                f'<path d="M 40 34 Q 68 8 64 -26" fill="none" stroke="{ink}" stroke-width="14" stroke-linecap="round"/>'
                f'<path d="M 40 34 Q 68 8 64 -26" fill="none" stroke="{body_col}" stroke-width="8" stroke-linecap="round"/>'
                f'<circle cx="64" cy="-30" r="8" fill="{acc_col}" stroke="{ink}" stroke-width="2.8"/>'
            )

    parts.append("</g>")
    return "".join(parts)


def build_crowd_svg(
    mode: str,
    width: int,
    height: int,
    format_name: str,
    count: int | None = None,
    outlier_index: int | None = None,
) -> str:
    """Density-capped crowd: homogeneous+1 outlier OR mixed-cast silhouettes."""
    cap = ext.CROWD_MAX_DENSITY[format_name]
    n = max(4, min(cap, int(count or (10 if format_name == "short_9_16" else 16))))
    cols = 4 if format_name == "short_9_16" else min(8, max(4, n // 2))
    rows = (n + cols - 1) // cols

    area_x = width * 0.14
    area_w = width * 0.72
    area_y = height * (0.40 if format_name == "short_9_16" else 0.44)
    area_h = height * (0.28 if format_name == "short_9_16" else 0.36)
    cell_w = area_w / max(1, cols)
    cell_h = area_h / max(1, rows)
    base_scale = 0.56 if format_name == "short_9_16" else 0.62
    out_idx = (n // 2) if outlier_index is None else max(0, min(n - 1, outlier_index))

    neutral_palette = ["#475569", "#526277", "#3E4C5E", "#64748B"]
    cast_keys = list(ext.FIXED_CAST.keys())
    items: list[str] = []

    for idx in range(n):
        r, c = divmod(idx, cols)
        cx = area_x + c * cell_w + cell_w / 2 + (8 if r % 2 else -8)
        cy = area_y + r * cell_h + cell_h / 2
        if mode == "crowd_outlier":
            is_outlier = idx == out_idx
            spec = {
                "primary_color": ext.BRAND_PALETTE["accent_amber"] if is_outlier else neutral_palette[idx % len(neutral_palette)],
                "accent_color": ext.BRAND_PALETTE["mascot_teal"] if is_outlier else "#334155",
                "prop": "none",
            }
            if is_outlier:
                items.append(
                    f'<circle cx="{cx:.1f}" cy="{cy + 6:.1f}" r="{72 * base_scale:.1f}" '
                    f'fill="none" stroke="{ext.BRAND_PALETTE["accent_amber"]}" stroke-width="5" stroke-dasharray="10 6"/>'
                )
            items.append(
                _character_svg(
                    spec, cx, cy,
                    scale=base_scale * (1.16 if is_outlier else 0.92),
                    expression="surprised" if is_outlier else "neutral",
                    silhouette_only=not is_outlier,
                )
            )
        else:
            key = cast_keys[idx % len(cast_keys)]
            base = dict(ext.FIXED_CAST[key])
            items.append(_character_svg(base, cx, cy, scale=base_scale * 0.95, expression="neutral", silhouette_only=True))
    return "".join(items)


def build_hybrid_scene_html(
    *,
    format_name: str,
    width: int,
    height: int,
    hud_state: str,
    headline: str,
    stat: str,
    body: str,
    source: str,
    mode: str = "character_hud",
    cast_member: str = "explainer",
    expression: str = "neutral",
    guest_spec: dict[str, Any] | None = None,
    comic_accent: bool = False,
) -> str:
    is_vertical = width < height
    top_pad = 228 if is_vertical else 92
    bottom_pad = 470 if is_vertical else 120
    side_pad = 64 if is_vertical else 96

    spec = guest_spec or ext.FIXED_CAST.get(cast_member, ext.FIXED_CAST["explainer"])
    # Occasional comic accent: crisp panel frame + speech bubble beat (<=15% of cues).
    comic_css = (
        f"border: 4px solid {ext.BRAND_PALETTE['ink_outline']}; "
        f"box-shadow: 12px 12px 0 {ext.BRAND_PALETTE['accent_amber']};"
        if comic_accent
        else f"border: 2px solid {ext.BRAND_PALETTE['border_hud']};"
    )

    if mode in {"crowd_outlier", "crowd_mixed"}:
        svg_layer = (
            f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            'style="position:absolute;inset:0;pointer-events:none;">'
            f'{build_crowd_svg(mode, width, height, format_name)}'
            '</svg>'
        )
    else:
        char_x = width * 0.50 if is_vertical else width * 0.77
        char_y = height * 0.59 if is_vertical else height * 0.58
        char_scale = 2.05 if is_vertical else 2.25
        bubble_html = ""
        if comic_accent:
            bx = width * 0.14 if is_vertical else width * 0.59
            by = height * 0.44 if is_vertical else height * 0.25
            bubble_html = (
                f'<rect x="{bx:.0f}" y="{by:.0f}" width="{360 if is_vertical else 310}" height="74" rx="22" '
                f'fill="{ext.BRAND_PALETTE["wordmark_white"]}" stroke="{ext.BRAND_PALETTE["ink_outline"]}" stroke-width="5"/>'
                f'<text x="{bx + 26:.0f}" y="{by + 48:.0f}" font-size="28" font-weight="700" '
                f'fill="{ext.BRAND_PALETTE["ink_outline"]}" font-family="DejaVu Sans, sans-serif">{html.escape(hud_state[:18])}</text>'
            )
        svg_layer = (
            f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            'style="position:absolute;inset:0;pointer-events:none;">'
            f'{bubble_html}'
            f'{_character_svg(spec, char_x, char_y, scale=char_scale, expression=expression)}'
            '</svg>'
        )

    h_esc = html.escape(headline[:92])
    s_esc = html.escape(stat[:26])
    b_esc = html.escape(body[:160])
    hud_esc = html.escape(hud_state.upper()[:24])
    src_esc = html.escape(source[:70])
    role_esc = html.escape(spec.get("display_label", "Host"))
    text_w = "100%" if is_vertical else "60%"

    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    position: relative;
    width: {width}px; height: {height}px; overflow: hidden;
    background:
      radial-gradient(circle at 80% 22%, rgba(24,184,172,0.14), transparent 44%),
      {ext.BRAND_PALETTE["bg_charcoal"]};
    color: {ext.BRAND_PALETTE["wordmark_white"]};
    font-family: "DejaVu Sans", "Liberation Sans", sans-serif;
  }}
  .frame {{
    position: absolute;
    top: {top_pad}px; bottom: {bottom_pad}px; left: {side_pad}px; right: {side_pad}px;
    background: rgba(27,34,44,0.88);
    border-radius: 26px;
    padding: {44 if is_vertical else 48}px;
    {comic_css}
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .hud-row {{ display: flex; justify-content: space-between; align-items: center; gap: 16px; }}
  .badge {{
    padding: 10px 20px; border-radius: 999px;
    background: rgba(24,184,172,0.16);
    border: 2px solid {ext.BRAND_PALETTE["mascot_teal"]};
    color: {ext.BRAND_PALETTE["mascot_teal"]};
    font-size: {24 if is_vertical else 21}px; font-weight: 700; letter-spacing: 0.12em;
  }}
  .cast-tag {{
    padding: 8px 16px; border-radius: 10px;
    background: rgba(244,180,41,0.14);
    border: 1px solid rgba(244,180,41,0.5);
    color: {ext.BRAND_PALETTE["accent_amber"]};
    font-size: {20 if is_vertical else 18}px; font-weight: 700;
  }}
  .copy {{ width: {text_w}; margin-top: 22px; }}
  .stat {{
    font-size: {96 if is_vertical else 98}px; font-weight: 700;
    color: {ext.BRAND_PALETTE["accent_amber"]}; line-height: 1.04;
  }}
  h1 {{
    margin-top: 16px; font-size: {48 if is_vertical else 48}px;
    line-height: 1.18; font-weight: 700;
  }}
  p {{
    margin-top: 16px; font-size: {30 if is_vertical else 27}px;
    color: {ext.BRAND_PALETTE["muted_slate"]}; line-height: 1.42;
  }}
  .footer {{
    border-top: 1px solid rgba(148,163,184,0.22);
    padding-top: 18px; font-size: {22 if is_vertical else 20}px;
    color: {ext.BRAND_PALETTE["muted_slate"]};
  }}
</style></head>
<body>
  <div class="frame">
    <div>
      <div class="hud-row">
        <div class="badge">{hud_esc}</div>
        <div class="cast-tag">{role_esc}</div>
      </div>
      <div class="copy">
        {f'<div class="stat">{s_esc}</div>' if s_esc else ''}
        <h1>{h_esc}</h1>
        <p>{b_esc}</p>
      </div>
    </div>
    <div class="footer">Source: {src_esc}</div>
  </div>
  {svg_layer}
</body>
</html>"""


def _render_scene_pillow_fallback(
    out_path: Path, width: int, height: int, hud_state: str, headline: str, stat: str, cast_member: str
) -> Path:
    img = Image.new("RGB", (width, height), ext.BRAND_PALETTE["bg_charcoal"])
    draw = ImageDraw.Draw(img)
    spec = ext.FIXED_CAST.get(cast_member, ext.FIXED_CAST["explainer"])
    font_big = ImageFont.load_default()
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",):
        if Path(p).exists():
            font_big = ImageFont.truetype(p, 52)
            break
    draw.rounded_rectangle((64, 180, width - 64, height - 420 if width < height else height - 120), radius=24, fill=ext.BRAND_PALETTE["bg_surface"], outline=ext.BRAND_PALETTE["border_hud"], width=3)
    draw.text((104, 230), f"[{hud_state}] {stat}", fill=ext.BRAND_PALETTE["accent_amber"], font=font_big)
    y = 330
    for line in textwrap.wrap(headline, width=26 if width < height else 40)[:4]:
        draw.text((104, y), line, fill=ext.BRAND_PALETTE["wordmark_white"], font=font_big)
        y += 66
    # Simple pill mascot placeholder matching brand geometry
    cx, cy = int(width * 0.72), int(height * 0.62)
    draw.rounded_rectangle((cx - 55, cy - 60, cx + 55, cy + 60), radius=34, fill=spec["primary_color"], outline=ext.BRAND_PALETTE["ink_outline"], width=5)
    img.save(out_path, format="PNG")
    return out_path


def assign_visual_directives(episode: dict[str, Any]) -> list[dict[str, Any]]:
    """Produce deterministic cast/crowd/comic directives keeping comic accents <=15%."""
    cues = episode.get("visual_cues", [])
    cast_cycle = ["explainer", "skeptic", "engineer", "optimist"]
    guest = select_optional_guest(episode.get("topic", ""))
    max_comic = max(0, int(len(cues) * ext.COMIC_ACCENT_MAX_RATIO))
    if max_comic == 0 and len(cues) >= 6:
        max_comic = 1
    comic_used = 0
    directives: list[dict[str, Any]] = []

    for idx, cue in enumerate(cues):
        is_first = idx == 0
        is_last = idx == len(cues) - 1
        cast_member = cast_cycle[idx % len(cast_cycle)]
        use_guest = guest["guest_id"] if (guest and idx == 1) else None
        comic_flag = False
        if is_first and comic_used < max_comic:
            mode = "comic_beat"
            comic_flag = True
            comic_used += 1
            hud_state = "HOOK CONTRAST"
            expr = "curious"
        elif idx == 2 and episode.get("format") == "long_16_9":
            mode = "crowd_outlier"
            hud_state = "OUTLIER CHECK"
            expr = "surprised"
        elif is_last:
            mode = "character_hud"
            hud_state = "KEY TAKEAWAY"
            expr = "amused"
        else:
            mode = "crowd_mixed" if (idx == 3 and len(cues) >= 5) else "character_hud"
            hud_state = "DATA CHECK" if idx % 2 else "BASELINE"
            expr = "skeptical" if cast_member == "skeptic" else "focused"

        directives.append(
            {
                "cue_id": cue["cue_id"],
                "mode": mode,
                "cast_member": cast_member,
                "guest_id": use_guest,
                "expression": expr,
                "hud_state": hud_state,
                "comic_accent": comic_flag,
            }
        )
    return directives


def render_hybrid_cue_png(
    *,
    out_path: Path,
    format_name: str,
    width: int,
    height: int,
    directive: dict[str, Any],
    headline: str,
    stat: str,
    body: str,
    source: str,
) -> Path:
    guest_spec = None
    if directive.get("guest_id"):
        for g in load_guest_catalog():
            if g.get("guest_id") == directive["guest_id"]:
                guest_spec = g
                break

    markup = build_hybrid_scene_html(
        format_name=format_name,
        width=width,
        height=height,
        hud_state=directive["hud_state"],
        headline=headline,
        stat=stat,
        body=body,
        source=source,
        mode=directive["mode"],
        cast_member=directive["cast_member"],
        expression=directive["expression"],
        guest_spec=guest_spec,
        comic_accent=bool(directive.get("comic_accent", False)),
    )
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
                page.set_content(markup, wait_until="load")
                page.screenshot(path=str(out_path), full_page=False)
                if out_path.exists() and out_path.stat().st_size > 1024:
                    return out_path
            finally:
                browser.close()
    except Exception as exc:
        logger.warning("Playwright hybrid scene render failed (%s); using Pillow fallback.", exc)

    return _render_scene_pillow_fallback(out_path, width, height, directive["hud_state"], headline, stat, directive["cast_member"])
