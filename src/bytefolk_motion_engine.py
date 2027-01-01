from __future__ import annotations

import html
import logging
import math
import re
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

import config
import config_bytefolk_ext as ext

logger = logging.getLogger(__name__)

# Colori ASS in formato &HAABBGGRR& (BGR, alpha 00 = opaco)
ASS_WHITE = "&H00FAF7F5&"
ASS_AMBER = "&H0029B4F4&"
ASS_BG_BOX = "&H80171514&"


def _hex_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _ease_out_px(start_px: float, delay_s: float, dur_s: float) -> str:
    """Espressione FFmpeg ease-out cubica priva di virgole esterne problematiche."""
    u = f"(1-min(max((t-{delay_s:.3f})/{dur_s:.3f},0),1))"
    return f"({start_px:.1f}*{u}*{u}*{u})"


def _fmt_ass_ts(seconds: float) -> str:
    cs_total = max(0, int(round(seconds * 100)))
    secs_total, cs = divmod(cs_total, 100)
    mins_total, secs = divmod(secs_total, 60)
    hrs, mins = divmod(mins_total, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}.{cs:02d}"


def _esc_ass_text(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").replace("{", "(").replace("}", ")")).strip()
    return clean


def build_animated_ass(
    segment_timings: list[dict[str, Any]],
    width: int,
    height: int,
    is_short: bool,
    out_ass: Path,
) -> Path:
    """Genera sottotitoli ASS con PlayRes reale, compatti, animati e con evidenziazione parola attiva."""
    font_size = 44 if is_short else 36
    margin_v = 280 if is_short else 52
    margin_lr = 84 if is_short else 160
    max_words = 4 if is_short else 7
    outline_px = 10 if is_short else 8

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Bytefolk,DejaVu Sans,{font_size},{ASS_WHITE},{ASS_AMBER},{ASS_BG_BOX},{ASS_BG_BOX},"
        f"-1,0,0,0,100,100,0.4,0,3,{outline_px},0,2,{margin_lr},{margin_lr},{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    for seg in segment_timings:
        words = _esc_ass_text(seg.get("text", "")).split()
        if not words:
            continue
        seg_start = float(seg["start_s"])
        seg_dur = max(0.3, float(seg["duration_s"]))

        chunks = [words[i : i + max_words] for i in range(0, len(words), max_words)]
        total_chars = max(1, sum(len(" ".join(c)) for c in chunks))
        chunk_cursor = seg_start

        for c_idx, chunk in enumerate(chunks):
            c_len = max(1, len(" ".join(chunk)))
            c_dur = seg_dur * (c_len / total_chars)
            c_end = seg_start + seg_dur if c_idx == len(chunks) - 1 else chunk_cursor + c_dur

            w_total_chars = max(1, sum(max(1, len(w)) for w in chunk))
            w_cursor = chunk_cursor
            for w_idx, _ in enumerate(chunk):
                w_dur = (c_end - chunk_cursor) * (max(1, len(chunk[w_idx])) / w_total_chars)
                w_end = c_end if w_idx == len(chunk) - 1 else w_cursor + w_dur

                styled_words: list[str] = []
                for j, w in enumerate(chunk):
                    if j == w_idx:
                        styled_words.append(f"{{\\c{ASS_AMBER}}}{w}{{\\c{ASS_WHITE}}}")
                    else:
                        styled_words.append(w)

                # Pop-in leggero sul primo word-step e fade-out pulito sull'ultimo
                anim_prefix = ""
                if w_idx == 0:
                    anim_prefix = "{\\fad(70,0)\\fscx93\\fscy93\\t(0,95,\\fscx100\\fscy100)}"
                elif w_idx == len(chunk) - 1:
                    anim_prefix = "{\\fad(0,70)}"

                if w_end - w_cursor >= 0.02:
                    events.append(
                        f"Dialogue: 0,{_fmt_ass_ts(w_cursor)},{_fmt_ass_ts(w_end)},Bytefolk,,0,0,0,,"
                        f"{anim_prefix}{' '.join(styled_words)}"
                    )
                w_cursor = w_end
            chunk_cursor = c_end

    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass


def compute_speech_windows(wav_path: Path, start_s: float, end_s: float, max_windows: int = 20) -> list[tuple[float, float]]:
    """Calcola intervalli relativi (in secondi dentro il beat) di voce attiva leggendo gli RMS dal WAV."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            nch = wf.getnchannels()
            sw = wf.getsampwidth()
            total_frames = wf.getnframes()
            if sw != 2 or sr <= 0:
                return [(0.15, max(0.3, (end_s - start_s) - 0.15))]

            s_frame = max(0, min(total_frames, int(start_s * sr)))
            e_frame = max(s_frame, min(total_frames, int(end_s * sr)))
            wf.setpos(s_frame)
            raw = wf.readframes(e_frame - s_frame)
    except Exception as exc:
        logger.warning("RMS lip-sync fallback (%s).", exc)
        return [(0.15, max(0.3, (end_s - start_s) - 0.15))]

    win_s = 0.09
    win_frames = max(1, int(sr * win_s))
    stride_bytes = nch * 2
    n_frames = len(raw) // stride_bytes
    if n_frames == 0:
        return []

    rms_vals: list[tuple[float, float]] = []
    sample_step = 8  # campionamento leggero e velocissimo
    for f0 in range(0, n_frames, win_frames):
        f1 = min(n_frames, f0 + win_frames)
        acc = 0.0
        cnt = 0
        for f in range(f0, f1, sample_step):
            off = f * stride_bytes
            val = struct.unpack_from("<h", raw, off)[0]
            acc += val * val
            cnt += 1
        rms = math.sqrt(acc / max(1, cnt))
        rms_vals.append((f0 / sr, rms))

    peak = max((v for _, v in rms_vals), default=0.0)
    if peak < 200.0:
        return []
    thresh = max(650.0, peak * 0.24)

    active: list[tuple[float, float]] = []
    cur_start: float | None = None
    for t0, rms in rms_vals:
        is_on = rms >= thresh
        if is_on and cur_start is None:
            cur_start = t0
        elif not is_on and cur_start is not None:
            active.append((round(cur_start, 2), round(t0 + win_s * 0.6, 2)))
            cur_start = None
    if cur_start is not None:
        active.append((round(cur_start, 2), round(end_s - start_s, 2)))

    # Unisce micro-pause < 0.09s per movimento naturale della bocca
    merged: list[tuple[float, float]] = []
    for a, b in active:
        if merged and a - merged[-1][1] < 0.09:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))

    # Mantiene l'espressione FFmpeg corta anche su beat lunghi
    while len(merged) > max_windows:
        merged_pairs: list[tuple[float, float]] = []
        i = 0
        while i < len(merged):
            if i + 1 < len(merged) and len(merged_pairs) < max_windows - (len(merged) - i - 2):
                merged_pairs.append((merged[i][0], merged[i + 1][1]))
                i += 2
            else:
                merged_pairs.append(merged[i])
                i += 1
        merged = merged_pairs
    return merged


def _speech_enable_expr(windows: list[tuple[float, float]]) -> str:
    if not windows:
        return "0"
    parts = [f"between(t,{a:.2f},{b:.2f})" for a, b in windows if b > a]
    return "+".join(parts) if parts else "0"


def _make_seamless_grid_tile(out_path: Path, width: int, height: int) -> Path:
    """Crea una griglia 2x2 perfettamente tileabile con cella 120px (divide esatto sia 1080 sia 1920)."""
    tw, th = width * 2, height * 2
    bg = _hex_rgb(ext.BRAND_PALETTE["bg_charcoal"])
    img = Image.new("RGB", (tw, th), bg)
    draw = ImageDraw.Draw(img)
    step = 120
    line_col = (34, 44, 58)
    dot_col = (24, 184, 172)
    dot_dim = (26, 56, 62)

    for x in range(0, tw, step):
        draw.line([(x, 0), (x, th)], fill=line_col, width=1)
    for y in range(0, th, step):
        draw.line([(0, y), (tw, y)], fill=line_col, width=1)
    for x in range(0, tw, step):
        for y in range(0, th, step):
            col = dot_col if ((x // step + y // step) % 5 == 0) else dot_dim
            r = 3 if col == dot_col else 2
            draw.ellipse((x - r, y - r, x + r, y + r), fill=col)

    img.save(out_path, format="PNG")
    return out_path


def _render_html_png(page: Any, markup: str, width: int, height: int, out_path: Path, *, transparent: bool = True) -> Path:
    page.set_viewport_size({"width": width, "height": height})
    page.set_content(markup, wait_until="domcontentloaded")
    page.screenshot(path=str(out_path), full_page=False, omit_background=transparent)
    return out_path


def _wrap_svg_doc(width: int, height: int, body_html: str, bg_css: str = "transparent") -> str:
    return (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>'
        f'<style>*{{box-sizing:border-box;margin:0;padding:0;}}'
        f'html,body{{width:{width}px;height:{height}px;overflow:hidden;background:{bg_css};'
        f'font-family:"DejaVu Sans","Liberation Sans",sans-serif;}}</style>'
        f'</head><body>{body_html}</body></html>'
    )


def _character_layer_svg(
    spec: dict[str, Any],
    expression: str,
    *,
    variant: str = "idle",
) -> str:
    """Ritorna SVG centrato in un box 240x290 per varianti 'idle', 'talk', 'blink_eyes'."""
    body_col = spec["primary_color"]
    acc_col = spec["accent_color"]
    ink = ext.BRAND_PALETTE["ink_outline"]
    white = ext.BRAND_PALETTE["wordmark_white"]
    stroke_w = 4.4

    if variant == "blink_eyes":
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-120 -115 240 290" width="240" height="290">',
            # Copre solo l'area occhi con il colore testa e disegna palpebre chiuse
            f'<rect x="-32" y="-30" width="64" height="28" rx="10" fill="{body_col}"/>',
            f'<path d="M -25 -14 Q -16 -6 -7 -14" stroke="{ink}" stroke-width="4" stroke-linecap="round" fill="none"/>',
            f'<path d="M 7 -14 Q 16 -6 25 -14" stroke="{ink}" stroke-width="4" stroke-linecap="round" fill="none"/>',
        ]
        if spec.get("glasses"):
            parts.append(
                f'<circle cx="-16" cy="-14" r="14" fill="none" stroke="{acc_col}" stroke-width="3.6"/>'
                f'<circle cx="16" cy="-14" r="14" fill="none" stroke="{acc_col}" stroke-width="3.6"/>'
                f'<line x1="-2" y1="-14" x2="2" y2="-14" stroke="{acc_col}" stroke-width="3.6"/>'
            )
        parts.append("</svg>")
        return "".join(parts)

    brow_l, brow_r = "M -24 -28 L -8 -28", "M 8 -28 L 24 -28"
    mouth_idle = "M -12 0 Q 0 8 12 0"
    mouth_talk = f'<ellipse cx="0" cy="4" rx="10" ry="7.5" fill="{ink}"/><ellipse cx="0" cy="7" rx="5.5" ry="3" fill="{ext.BRAND_PALETTE["accent_orange"]}"/>'
    if expression == "skeptical":
        brow_l, brow_r = "M -24 -24 L -8 -30", "M 8 -32 L 24 -26"
        mouth_idle = "M -11 4 Q 0 0 12 -3"
    elif expression == "surprised":
        brow_l, brow_r = "M -24 -34 L -8 -38", "M 8 -38 L 24 -34"
        mouth_idle = "M -7 3 A 7 7 0 1 0 7 3 A 7 7 0 1 0 -7 3"
    elif expression == "focused":
        brow_l, brow_r = "M -24 -26 L -8 -22", "M 8 -22 L 24 -26"
        mouth_idle = "M -10 2 L 10 2"
    elif expression == "warning":
        brow_l, brow_r = "M -24 -22 L -8 -30", "M 8 -30 L 24 -22"
        mouth_idle = "M -12 6 Q 0 -4 12 6"
    elif expression in {"curious", "amused"}:
        brow_l, brow_r = "M -24 -32 L -8 -34", "M 8 -30 L 24 -28"
        mouth_idle = "M -13 0 Q 0 12 13 0"

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-120 -115 240 290" width="240" height="290">',
        f'<rect x="-25" y="84" width="17" height="32" rx="8" fill="{acc_col}" stroke="{ink}" stroke-width="{stroke_w}"/>',
        f'<rect x="8" y="84" width="17" height="32" rx="8" fill="{acc_col}" stroke="{ink}" stroke-width="{stroke_w}"/>',
        f'<rect x="-42" y="18" width="84" height="76" rx="34" fill="{body_col}" stroke="{ink}" stroke-width="{stroke_w}"/>',
        f'<rect x="-44" y="-56" width="88" height="78" rx="30" fill="{body_col}" stroke="{ink}" stroke-width="{stroke_w}"/>',
        f'<ellipse cx="-16" cy="-14" rx="10" ry="11" fill="{white}" stroke="{ink}" stroke-width="2.5"/>',
        f'<ellipse cx="16" cy="-14" rx="10" ry="11" fill="{white}" stroke="{ink}" stroke-width="2.5"/>',
        f'<circle cx="-14" cy="-14" r="4.3" fill="{ink}"/>',
        f'<circle cx="18" cy="-14" r="4.3" fill="{ink}"/>',
        f'<path d="{brow_l}" stroke="{ink}" stroke-width="3.2" stroke-linecap="round" fill="none"/>',
        f'<path d="{brow_r}" stroke="{ink}" stroke-width="3.2" stroke-linecap="round" fill="none"/>',
        mouth_talk if variant == "talk" else f'<path d="{mouth_idle}" stroke="{ink}" stroke-width="3.3" stroke-linecap="round" fill="none"/>',
    ]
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

    prop = spec.get("prop", "none")
    if prop == "tablet":
        parts.append(
            f'<g transform="translate(42,44) rotate(-8)">'
            f'<rect x="-14" y="-22" width="38" height="48" rx="6" fill="#0F172A" stroke="{ink}" stroke-width="3"/>'
            f'<rect x="-8" y="-14" width="26" height="30" rx="3" fill="{ext.BRAND_PALETTE["mascot_teal"]}" opacity="0.88"/>'
            f'<rect x="-4" y="-2" width="5" height="14" fill="{ext.BRAND_PALETTE["accent_amber"]}"/>'
            f'<rect x="4" y="-10" width="5" height="22" fill="{white}"/>'
            f'<rect x="12" y="2" width="5" height="10" fill="{ext.BRAND_PALETTE["accent_amber"]}"/>'
            f'</g>'
        )
    elif prop == "clipboard":
        parts.append(
            f'<g transform="translate(42,42) rotate(6)">'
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
    parts.append("</svg>")
    return "".join(parts)


def _mini_silhouette_svg(color: str, accent: str, *, outlier: bool = False) -> str:
    ink = ext.BRAND_PALETTE["ink_outline"]
    white = ext.BRAND_PALETTE["wordmark_white"]
    face = (
        f'<ellipse cx="-12" cy="-10" rx="8" ry="9" fill="{white}" stroke="{ink}" stroke-width="2"/>'
        f'<ellipse cx="12" cy="-10" rx="8" ry="9" fill="{white}" stroke="{ink}" stroke-width="2"/>'
        f'<circle cx="-11" cy="-10" r="3.4" fill="{ink}"/><circle cx="13" cy="-10" r="3.4" fill="{ink}"/>'
        f'<circle cx="0" cy="6" r="5" fill="{ink}"/>'
    ) if outlier else ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-52 -58 104 150" width="104" height="150">'
        f'<rect x="-18" y="64" width="12" height="22" rx="6" fill="{accent}" stroke="{ink}" stroke-width="2.6"/>'
        f'<rect x="6" y="64" width="12" height="22" rx="6" fill="{accent}" stroke="{ink}" stroke-width="2.6"/>'
        f'<rect x="-31" y="14" width="62" height="58" rx="25" fill="{color}" stroke="{ink}" stroke-width="3"/>'
        f'<rect x="-33" y="-44" width="66" height="60" rx="22" fill="{color}" stroke="{ink}" stroke-width="3"/>'
        f'{face}</svg>'
    )


def _build_beat_plan(episode: dict[str, Any], audio_info: dict[str, Any]) -> list[dict[str, Any]]:
    """Crea la sequenza di beat animati (spezzando automaticamente i segmenti lunghi nel Long-form)."""
    is_short = episode["format"] == "short_9_16"
    cues_by_id = {c["cue_id"]: c for c in episode.get("visual_cues", [])}
    dirs_by_id = {d["cue_id"]: d for d in (episode.get("bytefolk_ext") or {}).get("visual_directives", [])}
    cast_cycle = ["explainer", "skeptic", "engineer", "optimist"]

    beats: list[dict[str, Any]] = []
    global_idx = 0

    for s_idx, seg in enumerate(audio_info["segment_timings"]):
        cue = cues_by_id.get(seg["visual_cue_id"], {})
        payload = cue.get("payload") or {}
        d = dirs_by_id.get(seg["visual_cue_id"], {})
        seg_start = float(seg["start_s"])
        seg_dur = max(1.0, float(seg["clip_duration_s"]))

        if is_short:
            n_splits = 2 if seg_dur > 13.0 else 1
        else:
            if seg_dur >= 28.0:
                n_splits = 3
            elif seg_dur >= 14.0:
                n_splits = 2
            else:
                n_splits = 1

        sub_dur = seg_dur / n_splits
        base_mode = str(d.get("mode") or ("chart" if cue.get("type") == "chart" else "character_hud"))
        if cue.get("type") == "chart":
            base_mode = "chart"
        base_cast = str(d.get("cast_member") or cast_cycle[s_idx % len(cast_cycle)])
        base_hud = str(d.get("hud_state") or cue.get("title") or "DATA CHECK").upper()[:20]
        base_expr = str(d.get("expression") or "focused")

        for sub_i in range(n_splits):
            b_start = seg_start + sub_i * sub_dur
            b_end = seg_start + seg_dur if sub_i == n_splits - 1 else b_start + sub_dur

            if sub_i == 0:
                mode = base_mode
                expr = base_expr
                hud = base_hud
            elif sub_i == 1:
                if base_mode == "chart":
                    mode = "crowd_outlier"
                    hud = "OUTLIER CHECK"
                    expr = "surprised"
                elif base_mode in {"crowd_outlier", "crowd_mixed"}:
                    mode = "curve_compare"
                    hud = "REAL CURVE"
                    expr = "skeptical"
                else:
                    mode = "curve_compare" if (s_idx % 2 == 0) else "crowd_outlier"
                    hud = "INTUITION GAP" if mode == "curve_compare" else "BASELINE CROWD"
                    expr = "curious"
            else:
                mode = "character_hud"
                hud = "KEY POINT"
                expr = "amused" if base_cast != "skeptic" else "skeptical"

            headline = str(payload.get("headline") or cue.get("title") or "").strip()
            if sub_i == 1 and mode == "curve_compare":
                headline = "Linear Guess vs Real System"
            elif sub_i == 2:
                headline = "What the Baseline Shows"

            beats.append(
                {
                    "beat_id": f"B{global_idx:02d}",
                    "start_s": round(b_start, 3),
                    "end_s": round(b_end, 3),
                    "duration_s": round(b_end - b_start, 3),
                    "mode": mode,
                    "cast_member": base_cast if sub_i != 2 else cast_cycle[(s_idx + 1) % len(cast_cycle)],
                    "expression": expr,
                    "hud_state": hud,
                    "comic_accent": bool(d.get("comic_accent", False) and sub_i == 0),
                    "headline": headline[:62],
                    "stat": str(payload.get("stat") or "")[:18],
                    "body": str(payload.get("body") or "")[:76] if (mode == "character_hud" or not is_short) else "",
                    "source": str(payload.get("source") or "Public source")[:56],
                    "chart_labels": list(payload.get("labels") or ["Baseline", "Reported"]),
                    "chart_values": [float(v) for v in (payload.get("values") or [40.0, 100.0])],
                    "chart_unit": str(payload.get("unit") or "").strip(),
                }
            )
            global_idx += 1
    return beats


def _render_chart_beat_layers(
    page: Any,
    bdir: Path,
    beat: dict[str, Any],
    width: int,
    height: int,
    is_short: bool,
) -> dict[str, Any]:
    """Esporta pannello opaco interno, barre individuali, cornice trasparente e badge valori."""
    if is_short:
        px, py, pw, ph = 72, 590, 936, 760
        baseline_local = 610
    else:
        px, py, pw, ph = 76, 350, 1080, 540
        baseline_local = 435

    vals = beat["chart_values"][:5] or [1.0, 2.0]
    labels = [str(x)[:16] for x in beat["chart_labels"][: len(vals)]]
    while len(labels) < len(vals):
        labels.append(f"#{len(labels) + 1}")
    unit = beat["chart_unit"]
    max_v = max((abs(v) for v in vals), default=1.0) or 1.0

    # Pannello opaco interno fino esattamente alla baseline (taglia pulito le barre che salgono!)
    grid_lines = []
    for i in range(1, 4):
        gy = int(baseline_local - (baseline_local - 60) * (i / 3))
        grid_lines.append(f'<line x1="36" y1="{gy}" x2="{pw - 36}" y2="{gy}" stroke="#2B3748" stroke-dasharray="8 8" stroke-width="2"/>')

    int_html = _wrap_svg_doc(
        pw,
        baseline_local,
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{pw}" height="{baseline_local}">'
        f'<rect x="0" y="0" width="{pw}" height="{baseline_local}" fill="{ext.BRAND_PALETTE["bg_surface"]}"/>'
        f'{"".join(grid_lines)}</svg>',
    )
    int_path = _render_html_png(page, int_html, pw, baseline_local, bdir / "chart_interior.png", transparent=False)

    # Singole barre + coordinate locali
    n = len(vals)
    slot_w = (pw - 110) / max(1, n)
    bar_w = int(min(150, slot_w * 0.56))
    bar_max_h = baseline_local - 92
    bars_meta: list[dict[str, Any]] = []

    for idx, val in enumerate(vals):
        bh = max(18, int(round((abs(val) / max_v) * bar_max_h)))
        bx_local = int(55 + idx * slot_w + (slot_w - bar_w) / 2)
        top_local = baseline_local - bh
        col = ext.BRAND_PALETTE["accent_amber"] if idx == n - 1 else ext.BRAND_PALETTE["mascot_teal"]

        bar_svg = _wrap_svg_doc(
            bar_w,
            bh,
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{bar_w}" height="{bh}">'
            f'<rect x="2" y="2" width="{bar_w - 4}" height="{bh + 14}" rx="14" fill="{col}" '
            f'stroke="{ext.BRAND_PALETTE["ink_outline"]}" stroke-width="4"/></svg>',
        )
        bar_path = _render_html_png(page, bar_svg, bar_w, bh, bdir / f"chart_bar_{idx}.png", transparent=True)

        lbl_val = f"{val:g}%" if unit == "%" else f"{val:g}"
        vw, vh = 180, 48
        val_html = _wrap_svg_doc(
            vw,
            vh,
            f'<div style="width:{vw}px;height:{vh}px;display:flex;align-items:center;justify-content:center;'
            f'font-size:32px;font-weight:700;color:{ext.BRAND_PALETTE["wordmark_white"]};">'
            f'{html.escape(lbl_val)}</div>',
        )
        val_path = _render_html_png(page, val_html, vw, vh, bdir / f"chart_val_{idx}.png", transparent=True)

        bars_meta.append(
            {
                "bar_path": bar_path,
                "val_path": val_path,
                "bx_local": bx_local,
                "top_local": top_local,
                "bh": bh,
                "vx": px + bx_local + (bar_w - vw) // 2,
                "vy": py + max(10, top_local - vh - 6),
                "delay": round(0.22 + idx * 0.18, 2),
            }
        )

    # Parte inferiore opaca + cornice esterna + etichette X
    x_labels = []
    for idx, lbl in enumerate(labels):
        cx = px + 55 + idx * slot_w + slot_w / 2
        x_labels.append(
            f'<text x="{cx:.1f}" y="{py + baseline_local + 54}" text-anchor="middle" '
            f'font-size="{25 if is_short else 22}" font-weight="700" fill="{ext.BRAND_PALETTE["wordmark_white"]}">'
            f'{html.escape(lbl)}</text>'
        )

    chrome_html = _wrap_svg_doc(
        width,
        height,
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
        f'<path d="M {px} {py + baseline_local} H {px + pw} V {py + ph - 24} '
        f'Q {px + pw} {py + ph} {px + pw - 24} {py + ph} H {px + 24} '
        f'Q {px} {py + ph} {px} {py + ph - 24} Z" fill="{ext.BRAND_PALETTE["bg_surface"]}"/>'
        f'<line x1="{px + 28}" y1="{py + baseline_local}" x2="{px + pw - 28}" y2="{py + baseline_local}" '
        f'stroke="{ext.BRAND_PALETTE["mascot_teal"]}" stroke-width="4" stroke-linecap="round"/>'
        f'{"".join(x_labels)}'
        f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="24" fill="none" '
        f'stroke="{ext.BRAND_PALETTE["border_hud"]}" stroke-width="3"/>'
        f'</svg>',
    )
    chrome_path = _render_html_png(page, chrome_html, width, height, bdir / "chart_chrome.png", transparent=True)
    return {
        "px": px,
        "py": py,
        "pw": pw,
        "baseline_local": baseline_local,
        "int_path": int_path,
        "chrome_path": chrome_path,
        "bars": bars_meta,
    }


def _render_curve_beat_layers(
    page: Any,
    bdir: Path,
    width: int,
    height: int,
    is_short: bool,
) -> dict[str, Path]:
    if is_short:
        px, py, pw, ph = 72, 600, 936, 720
    else:
        px, py, pw, ph = 76, 355, 1080, 530

    x0, y0 = px + 84, py + ph - 96
    x1, y1 = px + pw - 72, py + 92

    base = _wrap_svg_doc(
        width,
        height,
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
        f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="24" fill="{ext.BRAND_PALETTE["bg_surface"]}" '
        f'stroke="{ext.BRAND_PALETTE["border_hud"]}" stroke-width="3"/>'
        f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y0}" stroke="#475569" stroke-width="3.5"/>'
        f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y1}" stroke="#475569" stroke-width="3.5"/>'
        f'<text x="{x1}" y="{y0 + 42}" text-anchor="end" font-size="22" fill="{ext.BRAND_PALETTE["muted_slate"]}">Scale / Time</text>'
        f'<text x="{x0 + 14}" y="{y1 + 12}" font-size="22" fill="{ext.BRAND_PALETTE["muted_slate"]}">Impact</text>'
        f'</svg>',
    )
    linear = _wrap_svg_doc(
        width,
        height,
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
        f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{py + (ph * 0.44):.0f}" '
        f'stroke="{ext.BRAND_PALETTE["muted_slate"]}" stroke-width="6" stroke-dasharray="14 12" stroke-linecap="round"/>'
        f'<text x="{x0 + 170}" y="{py + (ph * 0.56):.0f}" font-size="24" font-weight="700" fill="{ext.BRAND_PALETTE["muted_slate"]}">Intuition (linear)</text>'
        f'</svg>',
    )
    real = _wrap_svg_doc(
        width,
        height,
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
        f'<path d="M {x0} {y0} C {x0 + (x1-x0)*0.45:.0f} {y0 - 20}, {x0 + (x1-x0)*0.72:.0f} {y0 - (y0-y1)*0.22:.0f}, {x1} {y1 + 18}" '
        f'fill="none" stroke="{ext.BRAND_PALETTE["mascot_teal"]}" stroke-width="8" stroke-linecap="round"/>'
        f'<circle cx="{x1 - 12}" cy="{y1 + 26}" r="14" fill="{ext.BRAND_PALETTE["accent_amber"]}" stroke="{ext.BRAND_PALETTE["ink_outline"]}" stroke-width="4"/>'
        f'<rect x="{x1 - 240}" y="{y1 + 48}" width="218" height="44" rx="12" fill="rgba(244,180,41,0.18)" stroke="{ext.BRAND_PALETTE["accent_amber"]}" stroke-width="2"/>'
        f'<text x="{x1 - 131}" y="{y1 + 77}" text-anchor="middle" font-size="21" font-weight="700" fill="{ext.BRAND_PALETTE["accent_amber"]}">Actual Curve</text>'
        f'</svg>',
    )
    return {
        "base": _render_html_png(page, base, width, height, bdir / "curve_base.png", transparent=True),
        "linear": _render_html_png(page, linear, width, height, bdir / "curve_linear.png", transparent=True),
        "real": _render_html_png(page, real, width, height, bdir / "curve_real.png", transparent=True),
    }


def _render_crowd_beat_layers(
    page: Any,
    bdir: Path,
    width: int,
    height: int,
    is_short: bool,
) -> dict[str, Any]:
    cols, rows = (4, 3) if is_short else (6, 2)
    area_x = 96 if is_short else 100
    area_w = 888 if is_short else 1040
    area_y = 640 if is_short else 410
    area_h = 680 if is_short else 430
    cell_w = area_w / cols
    cell_h = area_h / rows
    out_idx = (cols * rows) // 2 + (1 if is_short else 0)
    neutrals = ["#475569", "#526277", "#3E4C5E", "#64748B"]

    crowd_back: list[str] = []
    outlier_pos = (width // 2, height // 2)
    for idx in range(cols * rows):
        r, c = divmod(idx, cols)
        cx = area_x + c * cell_w + cell_w / 2
        cy = area_y + r * cell_h + cell_h / 2
        if idx == out_idx:
            outlier_pos = (int(cx), int(cy))
            continue
        svg = _mini_silhouette_svg(neutrals[idx % len(neutrals)], "#334155", outlier=False)
        crowd_back.append(f'<div style="position:absolute;left:{cx - 52:.0f}px;top:{cy - 75:.0f}px;">{svg}</div>')

    crowd_path = _render_html_png(
        page,
        _wrap_svg_doc(width, height, "".join(crowd_back)),
        width,
        height,
        bdir / "crowd_neutrals.png",
        transparent=True,
    )
    out_svg = _wrap_svg_doc(
        130,
        175,
        f'<div style="width:130px;height:175px;display:flex;align-items:center;justify-content:center;">'
        f'{_mini_silhouette_svg(ext.BRAND_PALETTE["accent_amber"], ext.BRAND_PALETTE["mascot_teal"], outlier=True)}</div>',
    )
    out_path = _render_html_png(page, out_svg, 130, 175, bdir / "crowd_outlier.png", transparent=True)

    ring_svg = _wrap_svg_doc(
        196,
        196,
        f'<svg xmlns="http://www.w3.org/2000/svg" width="196" height="196">'
        f'<circle cx="98" cy="98" r="84" fill="none" stroke="{ext.BRAND_PALETTE["accent_amber"]}" '
        f'stroke-width="6" stroke-dasharray="16 10"/></svg>',
    )
    ring_path = _render_html_png(page, ring_svg, 196, 196, bdir / "crowd_ring.png", transparent=True)
    return {"crowd_path": crowd_path, "out_path": out_path, "ring_path": ring_path, "ox": outlier_pos[0], "oy": outlier_pos[1]}


def _render_common_chrome(
    page: Any,
    bdir: Path,
    beat: dict[str, Any],
    spec: dict[str, Any],
    width: int,
    height: int,
    is_short: bool,
) -> dict[str, Path]:
    # 1. HUD pill compatto (lontano dal watermark fisso Bytefolk!)
    if is_short:
        hud_markup = _wrap_svg_doc(
            width,
            100,
            f'<div style="width:{width}px;height:100px;display:flex;align-items:center;justify-content:flex-end;padding:0 54px;">'
            f'<div style="padding:8px 20px;border-radius:999px;background:rgba(24,184,172,0.16);'
            f'border:2px solid {ext.BRAND_PALETTE["mascot_teal"]};color:{ext.BRAND_PALETTE["mascot_teal"]};'
            f'font-size:21px;font-weight:700;letter-spacing:0.10em;">{html.escape(beat["hud_state"])}</div></div>',
        )
        hud_h = 100
    else:
        hud_markup = _wrap_svg_doc(
            width,
            96,
            f'<div style="width:{width}px;height:96px;display:flex;align-items:center;gap:14px;padding:0 76px;">'
            f'<div style="padding:8px 20px;border-radius:999px;background:rgba(24,184,172,0.16);'
            f'border:2px solid {ext.BRAND_PALETTE["mascot_teal"]};color:{ext.BRAND_PALETTE["mascot_teal"]};'
            f'font-size:20px;font-weight:700;letter-spacing:0.10em;">{html.escape(beat["hud_state"])}</div>'
            f'<div style="padding:7px 14px;border-radius:10px;background:rgba(244,180,41,0.14);'
            f'border:1px solid rgba(244,180,41,0.45);color:{ext.BRAND_PALETTE["accent_amber"]};'
            f'font-size:18px;font-weight:700;">{html.escape(spec.get("display_label", "Host"))}</div></div>',
        )
        hud_h = 96
    hud_path = _render_html_png(page, hud_markup, width, hud_h, bdir / "hud_pill.png", transparent=True)

    # 2. Callout leggero e compatto (ZERO card gigante al centro!)
    cw = width - 136 if is_short else 1080
    ch = 250 if is_short else 190
    stat_html = (
        f'<div style="font-size:{58 if is_short else 54}px;font-weight:700;color:{ext.BRAND_PALETTE["accent_amber"]};'
        f'line-height:1.05;margin-bottom:6px;">{html.escape(beat["stat"])}</div>'
        if beat["stat"]
        else ""
    )
    body_html = (
        f'<div style="margin-top:8px;font-size:22px;color:{ext.BRAND_PALETTE["muted_slate"]};line-height:1.3;">'
        f'{html.escape(beat["body"])}</div>'
        if beat["body"]
        else ""
    )
    align_css = "text-align:center;" if is_short else "text-align:left;"
    callout_markup = _wrap_svg_doc(
        cw,
        ch,
        f'<div style="width:{cw}px;height:{ch}px;display:flex;flex-direction:column;justify-content:center;{align_css}">'
        f'{stat_html}'
        f'<div style="font-size:{35 if is_short else 33}px;font-weight:700;color:{ext.BRAND_PALETTE["wordmark_white"]};'
        f'line-height:1.18;">{html.escape(beat["headline"])}</div>'
        f'{body_html}</div>',
    )
    callout_path = _render_html_png(page, callout_markup, cw, ch, bdir / "callout.png", transparent=True)

    # 3. Fonte discreta in basso (non invade il centro)
    src_markup = _wrap_svg_doc(
        width,
        36,
        f'<div style="width:{width}px;height:36px;padding:0 {76 if not is_short else 64}px;'
        f'font-size:18px;color:{ext.BRAND_PALETTE["muted_slate"]};opacity:0.85;'
        f'text-align:{"center" if is_short else "left"};">Source: {html.escape(beat["source"])}</div>',
    )
    src_path = _render_html_png(page, src_markup, width, 36, bdir / "source_tag.png", transparent=True)
    return {"hud_path": hud_path, "callout_path": callout_path, "src_path": src_path}


def _render_char_poses(page: Any, bdir: Path, spec: dict[str, Any], expression: str) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    for var in ("idle", "talk", "blink_eyes"):
        svg = _character_layer_svg(spec, expression, variant=var)
        p = _render_html_png(page, _wrap_svg_doc(240, 290, svg), 240, 290, bdir / f"char_{var}.png", transparent=True)
        paths[var] = p
    return paths


def _render_beat_mp4(
    *,
    beat: dict[str, Any],
    clip_dur: float,
    width: int,
    height: int,
    fps: int,
    is_short: bool,
    grid_path: Path,
    layers: dict[str, Any],
    talk_windows: list[tuple[float, float]],
    out_mp4: Path,
) -> Path:
    dur_s = max(0.5, clip_dur)
    inputs: list[str] = []
    f_parts: list[str] = []

    def add_png(path: Path) -> int:
        idx = len(inputs) // 6
        inputs.extend(["-loop", "1", "-framerate", str(fps), "-t", f"{dur_s:.3f}", "-i", str(path)])
        return idx

    # 0. Sfondo solido + griglia scorrevole continua (fase legata a start_s -> zero salti ai tagli!)
    grid_idx = add_png(grid_path)
    x0 = int(round(beat["start_s"] * 26)) % width
    y0 = int(round(beat["start_s"] * 14)) % height
    f_parts.append(f"color=c={ext.BRAND_PALETTE['bg_charcoal']}:s={width}x{height}:r={fps}:d={dur_s:.3f}[base]")
    f_parts.append(f"[base][{grid_idx}:v]overlay=x='-mod(t*26+{x0},{width})':y='-mod(t*14+{y0},{height})'[vbg]")
    cur = "vbg"

    # 1. HUD pill compatto (scorre giu' leggermente)
    hud_idx = add_png(layers["chrome"]["hud_path"])
    hud_y = 122 if is_short else 24
    f_parts.append(f"[{cur}][{hud_idx}:v]overlay=x=0:y='{hud_y}+{_ease_out_px(-26, 0.0, 0.32)}'[vhud]")
    cur = "vhud"

    # 2. Callout testo compatto (fade + micro-slide)
    co_idx = add_png(layers["chrome"]["callout_path"])
    co_x = 68 if is_short else 76
    co_y = 265 if is_short else 135
    f_parts.append(f"[{co_idx}:v]format=rgba,fade=t=in:st=0.05:d=0.28:alpha=1[co_f]")
    f_parts.append(f"[{cur}][co_f]overlay=x={co_x}:y='{co_y}+{_ease_out_px(26, 0.05, 0.38)}'[vco]")
    cur = "vco"

    # 3. Contenuto HERO centrale animato
    mode = beat["mode"]
    if mode == "chart":
        ch = layers["chart"]
        int_idx = add_png(ch["int_path"])
        c_cur = f"cint0"
        f_parts.append(f"[{int_idx}:v]format=yuv420p[{c_cur}]")
        for k, bm in enumerate(ch["bars"]):
            b_idx = add_png(bm["bar_path"])
            nxt = f"cint{k + 1}"
            f_parts.append(
                f"[{c_cur}][{b_idx}:v]overlay=x={bm['bx_local']}:"
                f"y='{bm['top_local']}+{_ease_out_px(bm['bh'] + 6, bm['delay'], 0.52)}'[{nxt}]"
            )
            c_cur = nxt
        f_parts.append(f"[{cur}][{c_cur}]overlay=x={ch['px']}:y={ch['py']}[vch1]")
        chr_idx = add_png(ch["chrome_path"])
        f_parts.append(f"[{chr_idx}:v]format=rgba,fade=t=in:st=0.0:d=0.22:alpha=1[chc]")
        f_parts.append(f"[vch1][chc]overlay=x=0:y=0[vch2]")
        cur = "vch2"
        for k, bm in enumerate(ch["bars"]):
            v_idx = add_png(bm["val_path"])
            f_parts.append(f"[{v_idx}:v]format=rgba,fade=t=in:st={bm['delay'] + 0.34:.2f}:d=0.22:alpha=1[cv{k}]")
            f_parts.append(f"[{cur}][cv{k}]overlay=x={bm['vx']}:y={bm['vy']}[vcv{k}]")
            cur = f"vcv{k}"

    elif mode == "curve_compare":
        cv = layers["curve"]
        i_base = add_png(cv["base"])
        i_lin = add_png(cv["linear"])
        i_real = add_png(cv["real"])
        f_parts.append(f"[{cur}][{i_base}:v]overlay=x=0:y=0[vcv0]")
        f_parts.append(f"[{i_lin}:v]format=rgba,fade=t=in:st=0.25:d=0.35:alpha=1[lin_f]")
        f_parts.append(f"[vcv0][lin_f]overlay=x=0:y=0[vcv1]")
        f_parts.append(f"[{i_real}:v]format=rgba,fade=t=in:st=0.80:d=0.45:alpha=1[real_f]")
        f_parts.append(f"[vcv1][real_f]overlay=x=0:y='{_ease_out_px(18, 0.80, 0.45)}'[vcv2]")
        cur = "vcv2"

    elif mode in {"crowd_outlier", "crowd_mixed"}:
        cr = layers["crowd"]
        i_cr = add_png(cr["crowd_path"])
        i_out = add_png(cr["out_path"])
        i_ring = add_png(cr["ring_path"])
        f_parts.append(f"[{i_cr}:v]format=rgba,fade=t=in:st=0.05:d=0.35:alpha=1[cr_f]")
        f_parts.append(f"[{cur}][cr_f]overlay=x=0:y='{_ease_out_px(22, 0.05, 0.40)}'[vcr0]")
        ox_pos = cr["ox"] - 65
        oy_pos = cr["oy"] - 87
        f_parts.append(f"[vcr0][{i_out}:v]overlay=x={ox_pos}:y='{oy_pos}-6*abs(sin(t*3.0))'[vcr1]")
        f_parts.append(
            f"[vcr1][{i_ring}:v]overlay=x={cr['ox'] - 98}:y='{cr['oy'] - 98}-6*abs(sin(t*3.0))'"
            f":enable='lt(mod(t,1.1),0.72)'[vcr2]"
        )
        cur = "vcr2"

    # 4. Personaggio Bytefolk animato (sempre visibile su Short hero e sempre sul palco destro del Long-form!)
    show_char = (not is_short) or (mode == "character_hud") or (mode == "comic_beat")
    if show_char:
        ch_scale = 2.45 if is_short else 2.25
        cw_s, ch_s = int(round(240 * ch_scale)), int(round(290 * ch_scale))
        if is_short:
            tx, ty = (width - cw_s) // 2, 665
            ex, ey = 0.0, 64.0
        else:
            tx, ty = 1265, 225
            ex, ey = 84.0, 0.0

        talk_expr = _speech_enable_expr(talk_windows)
        i_idle = add_png(layers["char"]["idle"])
        i_talk = add_png(layers["char"]["talk"])
        i_blink = add_png(layers["char"]["blink_eyes"])

        f_parts.append(f"[{i_idle}:v]scale={cw_s}:{ch_s}[ci_s]")
        f_parts.append(f"[{i_talk}:v]scale={cw_s}:{ch_s}[ct_s]")
        f_parts.append(f"[{i_blink}:v]scale={cw_s}:{ch_s}[cb_s]")

        x_expr = f"{tx}+{_ease_out_px(ex, 0.0, 0.42)}"
        y_expr = f"{ty}+{_ease_out_px(ey, 0.0, 0.42)}+7*sin(2*PI*t/2.6)"
        f_parts.append(f"[{cur}][ci_s]overlay=x='{x_expr}':y='{y_expr}':enable='not({talk_expr})'[vch_i]")
        f_parts.append(f"[vch_i][ct_s]overlay=x='{x_expr}':y='{y_expr}':enable='{talk_expr}'[vch_t]")
        f_parts.append(
            f"[vch_t][cb_s]overlay=x='{x_expr}':y='{y_expr}':enable='lt(mod(t+0.8,3.2),0.14)'[vch_b]"
        )
        cur = "vch_b"

    # 5. Fonte discreta in basso
    i_src = add_png(layers["chrome"]["src_path"])
    src_y = 1480 if is_short else 946
    f_parts.append(f"[{cur}][{i_src}:v]overlay=x=0:y={src_y},format=yuv420p[vout]")

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", ";".join(f_parts),
        "-map", "[vout]",
        "-t", f"{dur_s:.3f}",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Motion beat FFmpeg failed ({beat['beat_id']}):\n{res.stderr[-1800:]}")
    return out_mp4


def _xfade_chain(clips: list[Path], local_durs: list[float], xfade_d: float, out_mp4: Path) -> Path:
    if len(clips) == 1:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(clips[0]), "-c", "copy", str(out_mp4)],
            capture_output=True, text=True, check=True,
        )
        return out_mp4

    inputs: list[str] = []
    for c in clips:
        inputs.extend(["-i", str(c)])

    f_parts: list[str] = []
    cur = "0:v"
    offset = 0.0
    for i in range(1, len(clips)):
        offset += local_durs[i - 1]
        trans = "smoothleft" if i % 2 else "fade"
        nxt = f"vx{i}" if i < len(clips) - 1 else "vfinal"
        f_parts.append(f"[{cur}][{i}:v]xfade=transition={trans}:duration={xfade_d:.3f}:offset={offset:.3f}[{nxt}]")
        cur = nxt

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", ";".join(f_parts),
        "-map", "[vfinal]",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg xfade failed:\n{res.stderr[-1500:]}")
    return out_mp4


def _xfade_batched(clips: list[Path], beat_durs: list[float], xfade_d: float, work_dir: Path) -> Path:
    """Esegue xfade a gruppi da max 6 clip per tenere la RAM bassa anche sui video lunghi."""
    if len(clips) <= 6:
        return _xfade_chain(clips, beat_durs, xfade_d, work_dir / "motion_merged.mp4")

    chunk_paths: list[Path] = []
    chunk_durs: list[float] = []
    for ci, start in enumerate(range(0, len(clips), 5)):
        sub_clips = clips[start : start + 5]
        sub_durs = beat_durs[start : start + 5]
        out_c = work_dir / f"motion_chunk_{ci:02d}.mp4"
        _xfade_chain(sub_clips, sub_durs, xfade_d, out_c)
        chunk_paths.append(out_c)
        chunk_durs.append(sum(sub_durs))

    return _xfade_chain(chunk_paths, chunk_durs, xfade_d, work_dir / "motion_merged.mp4")


def render_and_assemble_motion_video(
    episode: dict[str, Any],
    audio_info: dict[str, Any],
    work_dir: Path,
) -> Path:
    """Pipeline animata completa: layer Playwright -> clip 30fps -> xfade -> barra progresso + ASS."""
    profile = config.VIDEO_PROFILES[episode["format"]]
    width, height, fps = profile.width, profile.height, profile.fps
    is_short = episode["format"] == "short_9_16"

    motion_dir = work_dir / "motion"
    motion_dir.mkdir(parents=True, exist_ok=True)
    grid_path = _make_seamless_grid_tile(motion_dir / "grid_2x2.png", width, height)

    beats = _build_beat_plan(episode, audio_info)
    total_dur = max(float(audio_info["total_duration_s"]), beats[-1]["end_s"])
    xfade_d = min(0.26, min(b["duration_s"] for b in beats) * 0.22) if len(beats) > 1 else 0.0

    # 1. Esportazione layer PNG in UNA sola sessione Chromium (velocissimo!)
    from playwright.sync_api import sync_playwright

    beat_layers: list[dict[str, Any]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
            for beat in beats:
                bdir = motion_dir / beat["beat_id"]
                bdir.mkdir(parents=True, exist_ok=True)
                spec = ext.FIXED_CAST.get(beat["cast_member"], ext.FIXED_CAST["explainer"])
                layers: dict[str, Any] = {
                    "chrome": _render_common_chrome(page, bdir, beat, spec, width, height, is_short),
                    "char": _render_char_poses(page, bdir, spec, beat["expression"]),
                }
                if beat["mode"] == "chart":
                    layers["chart"] = _render_chart_beat_layers(page, bdir, beat, width, height, is_short)
                elif beat["mode"] == "curve_compare":
                    layers["curve"] = _render_curve_beat_layers(page, bdir, width, height, is_short)
                elif beat["mode"] in {"crowd_outlier", "crowd_mixed"}:
                    layers["crowd"] = _render_crowd_beat_layers(page, bdir, width, height, is_short)
                beat_layers.append(layers)
        finally:
            browser.close()

    # 2. Rendering clip animate 30fps con lip-sync RMS reale
    clips: list[Path] = []
    beat_durs: list[float] = []
    for idx, (beat, layers) in enumerate(zip(beats, beat_layers)):
        clip_dur = beat["duration_s"] + (xfade_d if idx < len(beats) - 1 else 0.0)
        talk_win = compute_speech_windows(audio_info["audio_path"], beat["start_s"], beat["end_s"])
        out_clip = motion_dir / f"{beat['beat_id']}.mp4"
        _render_beat_mp4(
            beat=beat,
            clip_dur=clip_dur,
            width=width,
            height=height,
            fps=fps,
            is_short=is_short,
            grid_path=grid_path,
            layers=layers,
            talk_windows=talk_win,
            out_mp4=out_clip,
        )
        clips.append(out_clip)
        beat_durs.append(beat["duration_s"])

    # 3. Transizioni xfade sincronizzate al millisecondo
    merged_mp4 = _xfade_batched(clips, beat_durs, xfade_d, motion_dir)

    # 4. Sottotitoli ASS compatti e animati + barra di avanzamento continua
    ass_path = build_animated_ass(audio_info["segment_timings"], width, height, is_short, work_dir / "captions.ass")
    bar_png = motion_dir / "progress_bar.png"
    Image.new("RGB", (width, 8), _hex_rgb(ext.BRAND_PALETTE["mascot_teal"])).save(bar_png, format="PNG")

    out_mp4 = work_dir / "assembled.mp4"
    vf = (
        f"[0:v][2:v]overlay=x='-{width}+{width}*min(t/{total_dur:.3f},1)':y={height - 8}[vbar];"
        f"[vbar]ass={ass_path.name}[vfinal]"
    )
    cmd = [
        "ffmpeg", "-y",
        "-i", str(merged_mp4.resolve()),
        "-i", str(audio_info["audio_path"].resolve()),
        "-loop", "1", "-framerate", str(fps), "-t", f"{total_dur:.3f}", "-i", str(bar_png.resolve()),
        "-filter_complex", vf,
        "-map", "[vfinal]", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart",
        str(out_mp4.resolve()),
    ]
    res = subprocess.run(cmd, cwd=str(ass_path.parent), capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg final motion assembly failed:\n{res.stderr[-1800:]}")
    return out_mp4
