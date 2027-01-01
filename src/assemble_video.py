from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import config


def _probe_media(path: Path) -> dict[str, Any]:
    cmd = [
        "ffprobe", "-v", "error",
        "-print_format", "json",
        "-show_format", "-show_streams",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def _render_segment_clip(
    asset: dict[str, Any],
    out_mp4: Path,
    duration_s: float,
    width: int,
    height: int,
    fps: int,
) -> Path:
    dur = max(0.4, duration_s)
    frames = max(1, int(round(dur * fps)))

    if asset["kind"] == "video":
        vf = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps={fps},format=yuv420p"
        cmd = [
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(asset["path"]),
            "-t", f"{dur:.3f}", "-vf", vf,
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    elif asset.get("cue_type") == "ken_burns":
        # Leggero zoom deterministico senza vibrazioni
        vf = (
            f"zoompan=z='min(zoom+0.0005,1.06)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={width}x{height}:fps={fps},format=yuv420p"
        )
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", str(asset["path"]),
            "-t", f"{dur:.3f}", "-vf", vf,
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    else:
        vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=#141517,fps={fps},format=yuv420p"
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-framerate", str(fps), "-i", str(asset["path"]),
            "-t", f"{dur:.3f}", "-vf", vf,
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg segment clip failed ({out_mp4.name}):\n{res.stderr[-1200:]}")
    return out_mp4


def assemble_final_video(
    episode: dict[str, Any],
    rendered_cues: dict[str, dict[str, Any]],
    audio_info: dict[str, Any],
    work_dir: Path,
) -> Path:
    profile = config.VIDEO_PROFILES[episode["format"]]
    width, height, fps = profile.width, profile.height, profile.fps
    is_short = episode["format"] == "short_9_16"
    clips_dir = work_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    clip_paths: list[Path] = []
    for seg in audio_info["segment_timings"]:
        cue_id = seg["visual_cue_id"]
        if cue_id not in rendered_cues:
            raise KeyError(f"Missing rendered visual for cue {cue_id!r}")
        out_clip = clips_dir / f"{seg['segment_id']}.mp4"
        _render_segment_clip(
            rendered_cues[cue_id], out_clip, float(seg["clip_duration_s"]), width, height, fps
        )
        clip_paths.append(out_clip)

    concat_txt = clips_dir / "clips.txt"
    concat_txt.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in clip_paths) + "\n",
        encoding="utf-8",
    )
    video_only = work_dir / "video_only.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(video_only)],
        capture_output=True, text=True, check=True,
    )

    srt_path: Path = audio_info["srt_path"]
    margin_v = 110 if is_short else 28
    font_size = 18 if is_short else 20
    sub_style = (
        f"FontName=DejaVu Sans,FontSize={font_size},PrimaryColour=&H00F5F7FA&,"
        f"OutlineColour=&H00141517&,BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV={margin_v}"
    )

    out_mp4 = work_dir / "assembled.mp4"
    # cwd=srt_path.parent consente di passare un nome file relativo pulito al filtro subtitles di FFmpeg
    cmd = [
        "ffmpeg", "-y",
        "-i", str(video_only.resolve()),
        "-i", str(audio_info["audio_path"].resolve()),
        "-vf", f"subtitles={srt_path.name}:force_style='{sub_style}'",
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart",
        str(out_mp4.resolve()),
    ]
    res = subprocess.run(cmd, cwd=str(srt_path.parent), capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg final assembly failed:\n{res.stderr[-1500:]}")
    return out_mp4


def run_pre_upload_qa(video_path: Path, episode: dict[str, Any], audio_info: dict[str, Any]) -> dict[str, Any]:
    if not video_path.exists():
        raise RuntimeError(f"Final MP4 not found: {video_path}")
    size_bytes = video_path.stat().st_size
    if size_bytes < 100_000:
        raise RuntimeError(f"Final MP4 suspiciously small ({size_bytes} bytes)")

    info = _probe_media(video_path)
    streams = info.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream or not a_stream:
        raise RuntimeError("Final MP4 must contain both video and audio streams.")

    profile = config.VIDEO_PROFILES[episode["format"]]
    w, h = int(v_stream.get("width", 0)), int(v_stream.get("height", 0))
    if (w, h) != (profile.width, profile.height):
        raise RuntimeError(f"Resolution mismatch: expected {profile.width}x{profile.height}, got {w}x{h}")

    duration_s = float(info.get("format", {}).get("duration", 0.0))
    if duration_s < 5.0:
        raise RuntimeError(f"Video duration too short: {duration_s:.2f}s")

    return {
        "passed": True,
        "size_bytes": size_bytes,
        "width": w,
        "height": h,
        "duration_s": round(duration_s, 3),
        "audio_duration_s": audio_info["total_duration_s"],
        "within_target_window": profile.min_duration_s <= duration_s <= profile.max_duration_s,
    }
