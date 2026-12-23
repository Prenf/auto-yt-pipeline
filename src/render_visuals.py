from __future__ import annotations

import html
import logging
import textwrap
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw, ImageFont

import config

logger = logging.getLogger(__name__)


def _load_pil_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _render_card_pillow(
    out_path: Path,
    width: int,
    height: int,
    kicker: str,
    headline: str,
    stat: str,
    body: str,
    source: str,
) -> None:
    """Deterministic fallback renderer if Playwright Chromium fails."""
    img = Image.new("RGB", (width, height), config.THEME["bg"])
    draw = ImageDraw.Draw(img)
    pad_x = 80 if width < height else 110
    card_top = 240 if width < height else 120
    card_bottom = height - 480 if width < height else height - 150

    draw.rounded_rectangle(
        (pad_x, card_top, width - pad_x, card_bottom),
        radius=32,
        fill=config.THEME["surface"],
        outline=config.THEME["border"],
        width=4,
    )
    draw.rectangle((pad_x, card_top, pad_x + 12, card_bottom), fill=config.THEME["accent"])

    f_kicker = _load_pil_font(34 if width < height else 28, bold=True)
    f_stat = _load_pil_font(120 if width < height else 110, bold=True)
    f_title = _load_pil_font(56 if width < height else 52, bold=True)
    f_body = _load_pil_font(38 if width < height else 32, bold=False)
    f_src = _load_pil_font(28 if width < height else 24, bold=False)

    y = card_top + 70
    x = pad_x + 64
    max_chars_title = 24 if width < height else 42
    max_chars_body = 34 if width < height else 62

    draw.text((x, y), kicker.upper(), font=f_kicker, fill=config.THEME["accent"])
    y += 70
    if stat:
        draw.text((x, y), stat, font=f_stat, fill=config.THEME["accent_2"])
        y += 165
    for line in textwrap.wrap(headline, width=max_chars_title)[:4]:
        draw.text((x, y), line, font=f_title, fill=config.THEME["text"])
        y += 72
    y += 28
    for line in textwrap.wrap(body, width=max_chars_body)[:5]:
        draw.text((x, y), line, font=f_body, fill=config.THEME["muted"])
        y += 52
    draw.text((x, card_bottom - 75), f"Source: {source}"[:65], font=f_src, fill=config.THEME["muted"])
    img.save(out_path, format="PNG")


def _build_html_card_markup(
    width: int,
    height: int,
    kicker: str,
    headline: str,
    stat: str,
    body: str,
    source: str,
) -> str:
    is_vertical = width < height
    top_pad = 220 if is_vertical else 96
    bottom_pad = 470 if is_vertical else 130
    side_pad = 72 if is_vertical else 110
    stat_size = 112 if is_vertical else 108
    title_size = 58 if is_vertical else 54
    body_size = 36 if is_vertical else 30

    k = html.escape(kicker.upper())
    h = html.escape(headline)
    s = html.escape(stat)
    b = html.escape(body)
    src = html.escape(source)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: {width}px;
    height: {height}px;
    overflow: hidden;
    background:
      radial-gradient(circle at 82% 18%, rgba(56,189,248,0.16), transparent 45%),
      radial-gradient(circle at 15% 82%, rgba(52,211,153,0.12), transparent 42%),
      {config.THEME["bg"]};
    color: {config.THEME["text"]};
    font-family: "DejaVu Sans", "Liberation Sans", sans-serif;
    padding: {top_pad}px {side_pad}px {bottom_pad}px {side_pad}px;
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .grid-overlay {{
    position: fixed;
    inset: 0;
    background-image:
      linear-gradient(to right, rgba(148,163,184,0.06) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(148,163,184,0.06) 1px, transparent 1px);
    background-size: 64px 64px;
    pointer-events: none;
  }}
  .card {{
    position: relative;
    width: 100%;
    height: 100%;
    background: linear-gradient(155deg, rgba(19,30,51,0.96), rgba(15,23,42,0.96));
    border: 2px solid {config.THEME["border"]};
    border-left: 10px solid {config.THEME["accent"]};
    border-radius: 30px;
    padding: {66 if is_vertical else 58}px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    box-shadow: 0 28px 80px rgba(0,0,0,0.45);
  }}
  .kicker {{
    display: inline-block;
    align-self: flex-start;
    padding: 12px 24px;
    border-radius: 999px;
    background: rgba(56,189,248,0.14);
    border: 1px solid rgba(56,189,248,0.4);
    color: {config.THEME["accent"]};
    font-size: {26 if is_vertical else 22}px;
    font-weight: 700;
    letter-spacing: 0.14em;
  }}
  .stat {{
    margin-top: 28px;
    font-size: {stat_size}px;
    font-weight: 700;
    color: {config.THEME["accent_2"]};
    line-height: 1.05;
  }}
  h1 {{
    margin-top: 24px;
    font-size: {title_size}px;
    line-height: 1.18;
    font-weight: 700;
    color: {config.THEME["text"]};
  }}
  p.body {{
    margin-top: 26px;
    font-size: {body_size}px;
    line-height: 1.48;
    color: {config.THEME["muted"]};
    max-width: 94%;
  }}
  .footer {{
    border-top: 1px solid rgba(148,163,184,0.2);
    padding-top: 24px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: {24 if is_vertical else 21}px;
    color: {config.THEME["muted"]};
  }}
  .dot {{
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: {config.THEME["accent"]};
    display: inline-block;
    margin-right: 12px;
  }}
</style>
</head>
<body>
  <div class="grid-overlay"></div>
  <div class="card">
    <div>
      <div class="kicker">{k}</div>
      {f'<div class="stat">{s}</div>' if s else ''}
      <h1>{h}</h1>
      <p class="body">{b}</p>
    </div>
    <div class="footer">
      <div><span class="dot"></span>Verified source: {src}</div>
      <div>DATA BRIEF</div>
    </div>
  </div>
</body>
</html>
"""


def _render_chart_matplotlib(out_path: Path, width: int, height: int, title: str, payload: dict[str, Any]) -> bool:
    series = payload.get("series") or []
    if not series:
        return False
    is_vertical = width < height
    dpi = 100
    fig = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi, facecolor=config.THEME["bg"])
    try:
        if is_vertical:
            ax = fig.add_axes([0.14, 0.34, 0.76, 0.40], facecolor=config.THEME["surface"])
        else:
            ax = fig.add_axes([0.22, 0.24, 0.68, 0.52], facecolor=config.THEME["surface"])

        labels = [textwrap.shorten(str(s.get("label", "Item")), width=24, placeholder="...") for s in series]
        values = [float(s.get("value", 0.0)) for s in series]
        displays = [str(s.get("display", s.get("value", ""))) for s in series]
        colors = [config.THEME["accent"] if i == 0 else config.THEME["accent_2"] for i in range(len(series))]

        y_pos = list(range(len(labels)))[::-1]
        bars = ax.barh(y_pos, values, color=colors, height=0.58, edgecolor="none")
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels, color=config.THEME["text"], fontsize=22 if is_vertical else 20, fontweight="bold")
        ax.tick_params(axis="x", colors=config.THEME["muted"], labelsize=18)
        ax.grid(axis="x", color=config.THEME["border"], linestyle="--", linewidth=1.2, alpha=0.75)
        ax.set_axisbelow(True)

        max_val = max((abs(v) for v in values), default=1.0) or 1.0
        ax.set_xlim(0, max_val * 1.32)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.spines["left"].set_color(config.THEME["border"])
        ax.spines["bottom"].set_color(config.THEME["border"])

        for bar, disp in zip(bars, displays):
            ax.text(
                bar.get_width() + max_val * 0.03,
                bar.get_y() + bar.get_height() / 2,
                disp,
                va="center",
                ha="left",
                color=config.THEME["text"],
                fontsize=22 if is_vertical else 20,
                fontweight="bold",
            )

        title_y = 0.87 if is_vertical else 0.88
        sub_y = 0.81 if is_vertical else 0.81
        fig.text(
            0.08, title_y,
            textwrap.shorten(title, width=42 if is_vertical else 68, placeholder="..."),
            color=config.THEME["text"],
            fontsize=34 if is_vertical else 32,
            fontweight="bold",
        )
        fig.text(
            0.08, sub_y,
            str(payload.get("subtitle", ""))[:80],
            color=config.THEME["accent"],
            fontsize=22 if is_vertical else 20,
        )
        fig.text(
            0.08, 0.27 if is_vertical else 0.14,
            f"Source: {payload.get('source', 'Public record')[:75]}",
            color=config.THEME["muted"],
            fontsize=19,
        )

        # Save at exact canvas pixels (no bbox_inches='tight').
        fig.savefig(out_path, dpi=dpi, facecolor=config.THEME["bg"])
        return out_path.exists() and out_path.stat().st_size > 1024
    except Exception as exc:
        logger.warning("Matplotlib chart render failed: %s", exc)
        return False
    finally:
        plt.close(fig)


def _render_cards_with_playwright(jobs: list[tuple[Path, str, int, int]]) -> set[Path]:
    succeeded: set[Path] = set()
    if not jobs:
        return succeeded
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for out_path, markup, width, height in jobs:
                    page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
                    try:
                        page.set_content(markup, wait_until="load")
                        page.screenshot(path=str(out_path), full_page=False)
                        if out_path.exists() and out_path.stat().st_size > 1024:
                            succeeded.add(out_path)
                    finally:
                        page.close()
            finally:
                browser.close()
    except Exception as exc:
        logger.warning("Playwright Chromium rendering failed (%s); falling back to Pillow.", exc)
    return succeeded


def render_episode_visuals(episode: dict[str, Any], work_dir: Path) -> dict[str, dict[str, Any]]:
    profile = config.VIDEO_PROFILES[episode["format"]]
    width, height = profile.width, profile.height
    visuals_dir = work_dir / "visuals"
    visuals_dir.mkdir(parents=True, exist_ok=True)

    rendered: dict[str, dict[str, Any]] = {}
    playwright_jobs: list[tuple[Path, str, int, int]] = []
    fallback_meta: dict[Path, dict[str, str]] = {}

    for cue in episode["visual_cues"]:
        cue_id = cue["cue_id"]
        cue_type = cue["type"]
        payload = cue.get("payload", {})
        png_path = visuals_dir / f"{cue_id}.png"

        if cue_type == "stock_clip" and cue.get("clip_hint"):
            clip_path = config.STOCK_CLIPS_DIR / str(cue["clip_hint"])
            if clip_path.exists() and clip_path.stat().st_size > 10_000:
                rendered[cue_id] = {"kind": "video", "path": clip_path, "cue_type": "stock_clip"}
                continue
            logger.info("Local stock clip missing for %s; using deterministic html_card fallback.", cue_id)
            cue_type = "html_card"

        if cue_type == "chart":
            ok = _render_chart_matplotlib(png_path, width, height, cue["title"], payload)
            if ok:
                rendered[cue_id] = {"kind": "image", "path": png_path, "cue_type": "chart"}
                continue
            cue_type = "html_card"

        kicker = str(payload.get("kicker") or "DATA BRIEF")
        headline = str(payload.get("headline") or cue["title"])
        stat = str(payload.get("stat") or "")
        body = str(payload.get("body") or payload.get("subtitle") or "")
        source = str(payload.get("source") or "Public source")

        markup = _build_html_card_markup(width, height, kicker, headline, stat, body, source)
        playwright_jobs.append((png_path, markup, width, height))
        fallback_meta[png_path] = {
            "kicker": kicker,
            "headline": headline,
            "stat": stat,
            "body": body,
            "source": source,
        }
        rendered[cue_id] = {"kind": "image", "path": png_path, "cue_type": cue_type}

    # Optional 16:9 thumbnail (1280x720) for long-form uploads
    thumb_path = work_dir / "thumbnail_16_9.png"
    if episode["format"] == "long_16_9":
        f0 = episode["facts"][0]
        src_name = f0["source_name"]
        thumb_markup = _build_html_card_markup(
            1280, 720, "DATA BREAKDOWN", episode["topic"][:64], f0["value"], f"Key verified figures from {src_name}", src_name
        )
        playwright_jobs.append((thumb_path, thumb_markup, 1280, 720))
        fallback_meta[thumb_path] = {
            "kicker": "DATA BREAKDOWN",
            "headline": episode["topic"][:64],
            "stat": f0["value"],
            "body": f"Key verified figures from {src_name}",
            "source": src_name,
        }

    ok_paths = _render_cards_with_playwright(playwright_jobs)
    for out_path, _markup, w, h in playwright_jobs:
        if out_path not in ok_paths:
            m = fallback_meta[out_path]
            _render_card_pillow(out_path, w, h, m["kicker"], m["headline"], m["stat"], m["body"], m["source"])

    for cue_id, asset in rendered.items():
        path: Path = asset["path"]
        if not path.exists() or path.stat().st_size < 1024:
            raise RuntimeError(f"Visual asset verification failed for cue {cue_id}: {path}")

    return rendered
