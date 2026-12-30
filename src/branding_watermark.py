from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import config
import config_bytefolk_ext as ext

logger = logging.getLogger(__name__)


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()


def _apply_fixed_opacity(img: Image.Image, opacity: float) -> Image.Image:
    rgba = img.convert("RGBA")
    r, g, b, a = rgba.split()
    alpha_scale = max(0.05, min(1.0, float(opacity)))
    a = a.point(lambda px: int(round(px * alpha_scale)))
    return Image.merge("RGBA", (r, g, b, a))


def _render_fixed_text_badge(out_path: Path, width_px: int, font_size: int, opacity: float) -> Path:
    """Strict deterministic fallback: static text-only watermark reading exactly 'Bytefolk'."""
    text = ext.BRAND_NAME  # locked "Bytefolk"
    font = _load_bold_font(font_size)

    probe = Image.new("RGBA", (max(width_px, 240), 96), (0, 0, 0, 0))
    d_probe = ImageDraw.Draw(probe)
    bbox = d_probe.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

    pad_x, pad_y = 18, 10
    canvas_w = max(width_px, tw + pad_x * 2 + 20)
    canvas_h = th + pad_y * 2 + 4
    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Subtle fixed flat charcoal pill + teal dot aligned to Bytefolk banner palette.
    draw.rounded_rectangle(
        (0, 0, canvas_w - 1, canvas_h - 1),
        radius=12,
        fill=(20, 21, 23, 210),
        outline=(43, 55, 72, 230),
        width=2,
    )
    dot_r = 5
    dot_cx = pad_x + dot_r
    dot_cy = canvas_h // 2
    draw.ellipse((dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r), fill=(24, 184, 172, 255))

    tx = dot_cx + dot_r + 10
    ty = (canvas_h - th) // 2 - bbox[1]
    draw.text((tx, ty), text, font=font, fill=(245, 247, 250, 255))

    _apply_fixed_opacity(img, opacity).save(out_path, format="PNG")
    return out_path


def _rasterize_svg_once(svg_path: Path, out_png: Path, width_px: int, opacity: float) -> bool:
    try:
        from playwright.sync_api import sync_playwright

        svg_content = svg_path.read_text(encoding="utf-8")
        html_doc = (
            "<!DOCTYPE html><html><body style='margin:0;padding:0;background:transparent;'>"
            f"<div style='width:{width_px}px;display:inline-block;'>{svg_content}</div>"
            "</body></html>"
        )
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": width_px + 20, "height": 220}, device_scale_factor=1)
                page.set_content(html_doc, wait_until="load")
                loc = page.locator("div").first
                tmp_png = out_png.with_suffix(".tmp.png")
                loc.screenshot(path=str(tmp_png), omit_background=True)
                img = Image.open(tmp_png).convert("RGBA")
                _apply_fixed_opacity(img, opacity).save(out_png, format="PNG")
                tmp_png.unlink(missing_ok=True)
                return out_png.exists() and out_png.stat().st_size > 256
            finally:
                browser.close()
    except Exception as exc:
        logger.warning("SVG watermark rasterization failed (%s); falling back to static 'Bytefolk' text.", exc)
        return False


def build_locked_watermark_png(format_name: str, out_dir: Path | None = None) -> tuple[Path, str]:
    """Return (deterministic RGBA PNG path, mode) for the locked Bytefolk watermark."""
    if format_name not in ext.WATERMARK_LOCK:
        raise ValueError(f"Unsupported format for watermark lock: {format_name!r}")
    lock = ext.WATERMARK_LOCK[format_name]
    target_dir = out_dir or (config.BUILD_DIR / "branding")
    target_dir.mkdir(parents=True, exist_ok=True)
    out_png = target_dir / f"watermark_{format_name}.png"
    target_w = int(lock["width_px"])
    opacity = float(lock["opacity"])

    # Priority 1: static PNG asset
    if ext.WATERMARK_PNG_PATH.exists() and ext.WATERMARK_PNG_PATH.stat().st_size > 256:
        src = Image.open(ext.WATERMARK_PNG_PATH).convert("RGBA")
        scale = target_w / max(1, src.width)
        resized = src.resize((target_w, max(1, int(round(src.height * scale)))), Image.Resampling.LANCZOS)
        _apply_fixed_opacity(resized, opacity).save(out_png, format="PNG")
        return out_png, "asset_png"

    # Priority 2: static SVG asset
    if ext.WATERMARK_SVG_PATH.exists() and ext.WATERMARK_SVG_PATH.stat().st_size > 64:
        if _rasterize_svg_once(ext.WATERMARK_SVG_PATH, out_png, target_w, opacity):
            return out_png, "asset_svg"

    # Priority 3: strict static text fallback reading exactly "Bytefolk"
    _render_fixed_text_badge(out_png, target_w, int(lock["font_size"]), opacity)
    return out_png, "text_fallback"


def _overlay_coords_expr(format_name: str) -> str:
    lock = ext.WATERMARK_LOCK[format_name]
    anchor = lock["anchor"]
    px = int(lock["pad_x"])
    py = int(lock["pad_y"])
    # Follows FFmpeg overlay filter syntax (W/H main frame, w/h watermark).
    if anchor == "top_right":
        return f"x=W-w-{px}:y={py}"
    if anchor == "bottom_right":
        return f"x=W-w-{px}:y=H-h-{py}"
    if anchor == "bottom_left":
        return f"x={px}:y=H-h-{py}"
    return f"x={px}:y={py}"  # top_left (default safe zone for 9:16 Shorts)


def apply_watermark_to_video(input_mp4: Path, format_name: str, output_mp4: Path | None = None) -> tuple[Path, str]:
    """Composite the locked Bytefolk watermark via FFmpeg overlay (keeps audio stream intact)."""
    wm_png, mode = build_locked_watermark_png(format_name, out_dir=input_mp4.parent)
    out_path = output_mp4 or input_mp4.with_name(f"{input_mp4.stem}_wm.mp4")
    coords = _overlay_coords_expr(format_name)

    cmd = [
        "ffmpeg", "-y",
        "-i", str(input_mp4),
        "-i", str(wm_png),
        "-filter_complex", f"[0:v][1:v]overlay={coords}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(out_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg watermark overlay failed ({res.returncode}):\n{res.stderr[-1200:]}")
    if not out_path.exists() or out_path.stat().st_size < 100_000:
        raise RuntimeError(f"Watermarked output video missing or invalid: {out_path}")
    return out_path, mode
