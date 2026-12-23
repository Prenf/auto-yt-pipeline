from __future__ import annotations

import logging
import math
import subprocess
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)


def _run_ffmpeg(cmd: list[str], cwd: Path | None = None) -> None:
    logger.debug("Running FFmpeg: %s", " ".join(cmd))
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg failed (code {res.returncode}):\n{res.stderr[-1800:]}")


def _render_image_clip(
    img_path: Path,
    out_mp4: Path,
    duration_s: float,
    width: int,
    height: int,
    fps: int,
    zoom_strength: float,
    zoom_in: bool,
) -> None:
    frames = max(1, int(math.ceil(duration_s * fps)))
    # Slight pre-upscale keeps Ken Burns pan/zoom smooth without hurting CI CPU time.
    up_w = int(round(width * 1.12))
    up_h = int(round(height * 1.12))
    step = zoom_strength / max(1, frames)
    if zoom_in:
        z_expr = f"min(zoom+{step:.6f},{1.0 + zoom_strength:.4f})"
    else:
        z_expr = f"if(eq(on,1),{1.0 + zoom_strength:.4f},max(zoom-{step:.6f},1.0))"

    vf = (
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=increase,"
        f"crop={up_w}:{up_h},"
        f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={width}x{height}:fps={fps},"
        f"format=yuv420p"
    )
    _run_ffmpeg(
        [
            "ffmpeg", "-y", "-i", str(img_path),
            "-vf", vf,
            "-t", f"{duration_s:.3f}",
            "-r", str(fps),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-an",
            str(out_mp4),
        ]
    )


def _render_stock_clip(
    clip_path: Path,
    out_mp4: Path,
    duration_s: float,
    width: int,
    height: int,
    fps: int,
) -> None:
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},setsar=1,fps={fps},format=yuv420p"
    )
    _run_ffmpeg(
        [
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(clip_path),
            "-vf", vf,
            "-t", f"{duration_s:.3f}",
            "-r", str(fps),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-an",
            str(out_mp4),
        ]
    )


def _mix_audio_with_ducking(
    narration_wav: Path,
    ambient_wav: Path,
    chime_wav: Path,
    transition_times_s: list[float],
    total_duration: float,
    out_wav: Path,
) -> None:
    inputs = ["-i", str(narration_wav), "-stream_loop", "-1", "-i", str(ambient_wav)]
    filter_parts = [
        "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[voice_main][voice_key]",
        "[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.16[amb_pre]",
        "[amb_pre][voice_key]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=320[amb_ducked]",
    ]
    mix_labels = ["[voice_main]", "[amb_ducked]"]

    # Add soft transition chimes at each visual cue switch (skip t=0).
    chime_times = [t for t in transition_times_s if t >= 0.4 and t < total_duration - 0.3][:10]
    if chime_times:
        inputs.extend(["-i", str(chime_wav)])
        split_labels = [f"[ch{i}]" for i in range(len(chime_times))]
        if len(chime_times) == 1:
            filter_parts.append(f"[2:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.35{split_labels[0]}")
        else:
            filter_parts.append(
                f"[2:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.35,"
                f"asplit={len(chime_times)}{''.join(split_labels)}"
            )
        for i, t_s in enumerate(chime_times):
            ms = int(round(t_s * 1000))
            out_lbl = f"[chd{i}]"
            filter_parts.append(f"{split_labels[i]}adelay={ms}|{ms}{out_lbl}")
            mix_labels.append(out_lbl)

    filter_parts.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
        "alimiter=limit=0.95[outa]"
    )

    _run_ffmpeg(
        [
            "ffmpeg", "-y",
            *inputs,
            "-filter_complex", ";".join(filter_parts),
            "-map", "[outa]",
            "-t", f"{total_duration:.3f}",
            "-ar", "48000", "-ac", "2",
            str(out_wav),
        ]
    )


def assemble_final_video(
    episode: dict[str, Any],
    audio_bundle: dict[str, Any],
    visuals: dict[str, dict[str, Any]],
    work_dir: Path,
) -> Path:
    profile = config.VIDEO_PROFILES[episode["format"]]
    clips_dir = work_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    concat_lines: list[str] = []
    transition_times: list[float] = []

    for idx, timing in enumerate(audio_bundle["segment_timings"]):
        cue_id = timing["visual_cue_id"]
        duration_s = float(timing["display_duration"])
        asset = visuals[cue_id]
        clip_out = clips_dir / f"clip_{idx:02d}.mp4"

        if idx > 0:
            transition_times.append(float(timing["start"]))

        if asset["kind"] == "video":
            _render_stock_clip(asset["path"], clip_out, duration_s, profile.width, profile.height, profile.fps)
        else:
            strength = 0.06 if asset["cue_type"] == "ken_burns" else 0.025
            _render_image_clip(
                asset["path"],
                clip_out,
                duration_s,
                profile.width,
                profile.height,
                profile.fps,
                zoom_strength=strength,
                zoom_in=(idx % 2 == 0),
            )
        concat_lines.append(f"file '{clip_out.name}'")

    concat_file = clips_dir / "clips.txt"
    concat_file.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    raw_video = work_dir / "video_raw.mp4"
    _run_ffmpeg(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "clips.txt", "-c", "copy", str(raw_video)],
        cwd=clips_dir,
    )

    mixed_audio = work_dir / "audio_mixed.wav"
    _mix_audio_with_ducking(
        narration_wav=audio_bundle["narration_wav"],
        ambient_wav=audio_bundle["ambient_wav"],
        chime_wav=audio_bundle["chime_wav"],
        transition_times_s=transition_times,
        total_duration=float(audio_bundle["total_duration"]),
        out_wav=mixed_audio,
    )

    final_mp4 = work_dir / "final.mp4"
    # Run from work_dir with relative captions.ass to prevent filter colon/space escaping bugs.
    _run_ffmpeg(
        [
            "ffmpeg", "-y",
            "-i", "video_raw.mp4",
            "-i", "audio_mixed.wav",
            "-vf", "ass=captions.ass",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            "-shortest",
            "final.mp4",
        ],
        cwd=work_dir,
    )
    if not final_mp4.exists() or final_mp4.stat().st_size < 100_000:
        raise RuntimeError(f"Final video output missing or suspiciously small: {final_mp4}")
    return final_mp4
