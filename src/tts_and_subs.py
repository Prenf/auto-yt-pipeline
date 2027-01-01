from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import textwrap
from pathlib import Path
from typing import Any

import edge_tts

import config

logger = logging.getLogger(__name__)

SSML_STRIP_RE = re.compile(r"<[^>]+>")


def _sanitize_for_tts(text: str) -> str:
    # edge-tts rifiuta SSML personalizzato: rimozione difensiva dei tag.
    clean = SSML_STRIP_RE.sub("", text or "")
    return re.sub(r"\s+", " ", clean).strip()


def _probe_duration(path: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return max(0.2, float(res.stdout.strip()))


async def _synthesize_one(text: str, out_mp3: Path, voice: str, rate: str, pitch: str) -> None:
    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            comm = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
            await comm.save(str(out_mp3))
            if out_mp3.exists() and out_mp3.stat().st_size > 256:
                return
        except Exception as exc:
            last_err = exc
            logger.warning("edge-tts attempt %d failed (%s); retrying...", attempt, exc)
            await asyncio.sleep(1.5 * attempt)
    raise RuntimeError(f"edge-tts failed after 3 attempts: {last_err}")


def _make_silence_mp3(out_mp3: Path, seconds: float) -> Path:
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"anullsrc=r={config.AUDIO_SAMPLE_RATE}:cl=stereo",
        "-t", f"{seconds:.3f}",
        "-c:a", "libmp3lame", "-b:a", "128k",
        str(out_mp3),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return out_mp3


def _fmt_srt_ts(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hrs, rem = divmod(ms_total, 3600000)
    mins, rem = divmod(rem, 60000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def _write_srt(segment_timings: list[dict[str, Any]], srt_path: Path, is_short: bool) -> Path:
    wrap_w = 28 if is_short else 44
    max_chunk_chars = 62 if is_short else 96
    lines: list[str] = []
    cue_num = 1

    for seg in segment_timings:
        text = seg["text"].strip()
        start_s = float(seg["start_s"])
        dur_s = max(0.3, float(seg["duration_s"]))
        words = text.split()
        if not words:
            continue

        chunks: list[str] = []
        buf: list[str] = []
        for w in words:
            cand = " ".join(buf + [w])
            if buf and len(cand) > max_chunk_chars:
                chunks.append(" ".join(buf))
                buf = [w]
            else:
                buf.append(w)
        if buf:
            chunks.append(" ".join(buf))

        total_chars = max(1, sum(len(c) for c in chunks))
        cursor = start_s
        for idx, chunk in enumerate(chunks):
            c_dur = dur_s * (len(chunk) / total_chars)
            end_s = start_s + dur_s if idx == len(chunks) - 1 else cursor + c_dur
            wrapped = "\n".join(textwrap.wrap(chunk, width=wrap_w)[:2])
            lines.append(f"{cue_num}\n{_fmt_srt_ts(cursor)} --> {_fmt_srt_ts(end_s)}\n{wrapped}\n")
            cue_num += 1
            cursor = end_s

    srt_path.write_text("\n".join(lines), encoding="utf-8")
    return srt_path


def _optional_whisper_qa(audio_path: Path) -> dict[str, Any]:
    if not config.ENABLE_WHISPER_QA:
        return {"enabled": False, "status": "skipped"}
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
        segs, info = model.transcribe(str(audio_path), beam_size=1)
        word_count = sum(len(s.text.split()) for s in segs)
        return {"enabled": True, "language": info.language, "words_transcribed": word_count}
    except Exception as exc:
        logger.warning("Optional Whisper QA skipped (%s).", exc)
        return {"enabled": True, "status": "error", "error": str(exc)}


def synthesize_episode_audio(episode: dict[str, Any], work_dir: Path) -> dict[str, Any]:
    """Sintetizza ogni segmento con edge-tts, concatena, normalizza con loudnorm e crea captions.srt."""
    profile = config.VIDEO_PROFILES[episode["format"]]
    is_short = episode["format"] == "short_9_16"
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    gap_s = 0.12 if is_short else 0.25
    gap_mp3 = _make_silence_mp3(audio_dir / "gap.mp3", gap_s)

    segment_timings: list[dict[str, Any]] = []
    concat_entries: list[Path] = []
    cursor_s = 0.0

    for idx, seg in enumerate(episode["narration_segments"]):
        seg_mp3 = audio_dir / f"{seg['segment_id']}.mp3"
        clean_text = _sanitize_for_tts(seg["text"])
        asyncio.run(_synthesize_one(clean_text, seg_mp3, profile.voice, profile.rate, profile.pitch))
        dur = _probe_duration(seg_mp3)

        tail_gap = gap_s if idx < len(episode["narration_segments"]) - 1 else 0.0
        segment_timings.append({
            "segment_id": seg["segment_id"],
            "visual_cue_id": seg["visual_cue_id"],
            "start_s": round(cursor_s, 3),
            "end_s": round(cursor_s + dur + tail_gap, 3),
            "duration_s": round(dur, 3),
            "clip_duration_s": round(dur + tail_gap, 3),
            "text": clean_text,
        })
        concat_entries.append(seg_mp3)
        if tail_gap > 0:
            concat_entries.append(gap_mp3)
        cursor_s += dur + tail_gap

    concat_list = audio_dir / "concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in concat_entries) + "\n",
        encoding="utf-8",
    )
    raw_audio = audio_dir / "voice_raw.wav"
    norm_audio = work_dir / "voice_norm.wav"

    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat_list),
            "-ar", str(config.AUDIO_SAMPLE_RATE), "-ac", "2",
            str(raw_audio),
        ],
        capture_output=True, text=True, check=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(raw_audio),
            "-af", f"loudnorm=I={config.TARGET_LUFS}:TP=-1.5:LRA=11",
            "-ar", str(config.AUDIO_SAMPLE_RATE), "-ac", "2",
            str(norm_audio),
        ],
        capture_output=True, text=True, check=True,
    )

    srt_path = _write_srt(segment_timings, work_dir / "captions.srt", is_short=is_short)
    total_dur = _probe_duration(norm_audio)
    return {
        "audio_path": norm_audio,
        "srt_path": srt_path,
        "total_duration_s": round(total_dur, 3),
        "segment_timings": segment_timings,
        "whisper_qa": _optional_whisper_qa(norm_audio),
    }
