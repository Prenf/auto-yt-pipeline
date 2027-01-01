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

BG_CHARCOAL = "#141517"
BG_SURFACE = "#1B222C"
TEAL = "#18B8AC"
AMBER = "#F4B429"
WHITE = "#F5F7FA"
SLATE = "#94A3B8"


def _render_chart_png(out_path: Path, width: int, height: int, payload: dict[str, Any], title: str) -> Path:
    dpi = 100
    fig, ax = plt.subplots(figsize=(width / dpi, height / dpi), dpi=dpi)
    fig.patch.set_facecolor(BG_CHARCOAL)
    ax.set_facecolor(BG_SURFACE)

    labels = [str(x) for x in (payload.get("labels") or ["Baseline", "Reported"])]
    raw_vals = payload.get("values") or [50.0, 100.0]
    vals = [float(v) for v in raw_vals]
    unit = str(payload.get("unit") or "").strip()
    source = str(payload.get("source") or "Public source").strip()

    colors = [TEAL if i != len(vals) - 1 else AMBER for i in range(len(vals))]
    bars = ax.bar(labels, vals, color=colors, width=0.52, edgecolor="#0B0E14", linewidth=2)

    max_v = max(vals) if vals else 1.0
    ax.set_ylim(0, max_v * 1.28 if max_v > 0 else 1.0)
    for bar, v in zip(bars, vals):
        label_txt = f"{v:g}%" if unit == "%" else f"{v:g}"
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + max_v * 0.04,
            label_txt,
            ha="center", va="bottom",
            color=WHITE, fontsize=22 if width < height else 20, fontweight="bold",
        )

    ax.set_title(title[:52], color=WHITE, fontsize=28 if width < height else 30, fontweight="bold", pad=28)
    ax.tick_params(axis="x", colors=WHITE, labelsize=18 if width < height else 18)
    ax.tick_params(axis="y", colors=SLATE, labelsize=15)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color("#2B3748")
    ax.grid(axis="y", color="#2B3748", linestyle="--", linewidth=1, alpha=0.6)

    if width < height:
        fig.subplots_adjust(left=0.14, right=0.92, top=0.78, bottom=0.32)
        fig.text(0.5, 0.27, f"Source: {source[:64]}", ha="center", color=SLATE, fontsize=16)
    else:
        fig.subplots_adjust(left=0.10, right=0.92, top=0.80, bottom=0.20)
        fig.text(0.5, 0.12, f"Source: {source[:80]}", ha="center", color=SLATE, fontsize=16)

    fig.savefig(out_path, dpi=dpi, facecolor=BG_CHARCOAL)
    plt.close(fig)
    return out_path


def _render_base_card_pillow(out_path: Path, width: int, height: int, headline: str, stat: str, body: str, source: str) -> Path:
    img = Image.new("RGB", (width, height), BG_CHARCOAL)
    draw = ImageDraw.Draw(img)
    font_title = ImageFont.load_default()
    font_body = ImageFont.load_default()
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
        if Path(p).exists():
            font_title = ImageFont.truetype(p, 54 if width < height else 52)
            font_body = ImageFont.truetype(p, 30 if width < height else 28)
            break

    top = 220 if width < height else 96
    bot = height - 470 if width < height else height - 120
    side = 64 if width < height else 96
    draw.rounded_rectangle((side, top, width - side, bot), radius=24, fill=BG_SURFACE, outline="#2B3748", width=3)

    y = top + 60
    if stat:
        draw.text((side + 44, y), stat[:24], fill=AMBER, font=font_title)
        y += 88
    for line in textwrap.wrap(headline, width=26 if width < height else 42)[:3]:
        draw.text((side + 44, y), line, fill=WHITE, font=font_title)
        y += 66
    y += 20
    for line in textwrap.wrap(body, width=38 if width < height else 64)[:4]:
        draw.text((side + 44, y), line, fill=SLATE, font=font_body)
        y += 42
    draw.text((side + 44, bot - 58), f"Source: {source[:64]}", fill=SLATE, font=font_body)
    img.save(out_path, format="PNG")
    return out_path


def _render_base_card_html(out_path: Path, width: int, height: int, headline: str, stat: str, body: str, source: str) -> Path:
    is_vertical = width < height
    markup = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>
<style>
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ width:{width}px; height:{height}px; background:{BG_CHARCOAL}; color:{WHITE}; font-family:"DejaVu Sans",sans-serif; position:relative; overflow:hidden; }}
  .card {{ position:absolute; top:{220 if is_vertical else 96}px; bottom:{470 if is_vertical else 120}px; left:{64 if is_vertical else 96}px; right:{64 if is_vertical else 96}px;
    background:{BG_SURFACE}; border:2px solid #2B3748; border-radius:26px; padding:52px; display:flex; flex-direction:column; justify-content:space-between; }}
  .stat {{ font-size:{92 if is_vertical else 96}px; font-weight:700; color:{AMBER}; margin-bottom:20px; }}
  h1 {{ font-size:{52 if is_vertical else 50}px; line-height:1.18; }}
  p {{ margin-top:20px; font-size:{30 if is_vertical else 28}px; color:{SLATE}; line-height:1.4; }}
  .src {{ border-top:1px solid rgba(148,163,184,0.22); padding-top:18px; font-size:22px; color:{SLATE}; }}
</style></head><body><div class="card"><div>
  {f'<div class="stat">{html.escape(stat[:24])}</div>' if stat else ''}
  <h1>{html.escape(headline[:92])}</h1>
  <p>{html.escape(body[:180])}</p>
</div><div class="src">Source: {html.escape(source[:72])}</div></div></body></html>"""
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
        logger.warning("Playwright base card failed (%s); falling back to Pillow.", exc)
    return _render_base_card_pillow(out_path, width, height, headline, stat, body, source)


def render_episode_visuals(episode: dict[str, Any], work_dir: Path) -> dict[str, dict[str, Any]]:
    profile = config.VIDEO_PROFILES[episode["format"]]
    width, height = profile.width, profile.height
    vis_dir = work_dir / "visuals"
    vis_dir.mkdir(parents=True, exist_ok=True)
    rendered: dict[str, dict[str, Any]] = {}
    stock_clips = sorted(config.STOCK_CLIPS_DIR.glob("*.mp4")) if config.STOCK_CLIPS_DIR.exists() else []
    stock_idx = 0

    for cue in episode["visual_cues"]:
        cue_id = cue["cue_id"]
        cue_type = cue["type"]
        payload = cue.get("payload") or {}
        png_path = vis_dir / f"{cue_id}.png"

        # Hook additivo Patch 1: cast ibrido + crowd engine se bytefolk_ext e valorizzato
        directives = (episode.get("bytefolk_ext") or {}).get("visual_directives", [])
        dir_match = next((d for d in directives if d.get("cue_id") == cue_id), None)
        if dir_match and cue_type in {"html_card", "ken_burns"}:
            from src.bytefolk_cast_and_crowd import render_hybrid_cue_png
            render_hybrid_cue_png(
                out_path=png_path,
                format_name=episode["format"],
                width=width,
                height=height,
                directive=dir_match,
                headline=str(payload.get("headline") or cue["title"]),
                stat=str(payload.get("stat") or ""),
                body=str(payload.get("body") or payload.get("subtitle") or ""),
                source=str(payload.get("source") or "Public source"),
            )
            rendered[cue_id] = {"kind": "image", "path": png_path, "cue_type": cue_type}
            continue

        if cue_type == "chart":
            _render_chart_png(png_path, width, height, payload, cue["title"])
            rendered[cue_id] = {"kind": "image", "path": png_path, "cue_type": cue_type}
        elif cue_type == "stock_clip" and stock_clips:
            clip = stock_clips[stock_idx % len(stock_clips)]
            stock_idx += 1
            rendered[cue_id] = {"kind": "video", "path": clip, "cue_type": cue_type}
        else:
            _render_base_card_html(
                png_path, width, height,
                headline=str(payload.get("headline") or cue["title"]),
                stat=str(payload.get("stat") or ""),
                body=str(payload.get("body") or payload.get("subtitle") or ""),
                source=str(payload.get("source") or "Public source"),
            )
            rendered[cue_id] = {"kind": "image", "path": png_path, "cue_type": cue_type}

    return rendered
