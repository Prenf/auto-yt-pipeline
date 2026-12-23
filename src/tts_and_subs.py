from __future__ import annotations

import asyncio
import inspect
import logging
import subprocess
import wave
from pathlib import Path
from typing import Any

import edge_tts
import numpy as np
from faster_whisper import WhisperModel

import config

logger = logging.getLogger(__name__)


def _fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _fmt_ass_time(seconds: float) -> str:
    cs_total = max(0, int(round(seconds * 100)))
    hours, rem = divmod(cs_total, 360_000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _fmt_chapter_time(seconds: float) -> str:
    sec_total = max(0, int(seconds))
    minutes, secs = divmod(sec_total, 60)
    return f"{minutes:02d}:{secs:02d}"


def _probe_duration(path: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


async def _synth_segment_async(text: str, out_mp3: Path, voice: str, fallback_voice: str, rate: str) -> None:
    last_err: Exception | None = None
    for attempt in range(1, 4):
        chosen_voice = fallback_voice if attempt == 3 else voice
        try:
            communicate = edge_tts.Communicate(text=text, voice=chosen_voice, rate=rate)
            await communicate.save(str(out_mp3))
            if out_mp3.exists() and out_mp3.stat().st_size > 512:
                return
            raise RuntimeError("edge-tts wrote empty audio file.")
        except Exception as exc:
            last_err = exc
            logger.warning("edge-tts attempt %d (%s) failed: %s", attempt, chosen_voice, exc)
            await asyncio.sleep(attempt * 2.5)
    raise RuntimeError(f"edge-tts failed after 3 attempts: {last_err}")


def _write_silence_wav(path: Path, duration_s: float, sample_rate: int = 48000) -> None:
    samples = np.zeros(int(sample_rate * duration_s), dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(np.repeat(samples[:, None], 2, axis=1).tobytes())


def generate_ambient_bed_wav(path: Path, duration_s: float, sample_rate: int = 48000) -> None:
    """Pure NumPy warm ambient drone (royalty-free, zero Content ID risk)."""
    n_samples = int(max(1.0, duration_s + 1.0) * sample_rate)
    t = np.arange(n_samples, dtype=np.float32) / sample_rate
    # Soft fifth-chord harmonic pad (A2, E3, B3, A3) with slow amplitude breathing
    lfo = 0.72 + 0.28 * np.sin(2.0 * np.pi * 0.08 * t)
    sig = (
        0.34 * np.sin(2.0 * np.pi * 110.0 * t)
        + 0.24 * np.sin(2.0 * np.pi * 164.81 * t)
        + 0.16 * np.sin(2.0 * np.pi * 220.0 * t)
        + 0.09 * np.sin(2.0 * np.pi * 246.94 * t)
    ) * lfo
    # Gentle fade in/out
    fade = min(int(1.8 * sample_rate), n_samples // 4)
    if fade > 0:
        sig[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
        sig[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    stereo = np.stack([sig * 0.92, np.roll(sig, 40) * 0.92], axis=1)
    pcm = np.clip(stereo * 32767.0 * 0.25, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def generate_transition_chime_wav(path: Path, sample_rate: int = 48000) -> None:
    """Short soft UI tick/chime played quietly at visual cue transitions."""
    dur = 0.24
    t = np.arange(int(dur * sample_rate), dtype=np.float32) / sample_rate
    env = np.exp(-t * 18.0) * np.minimum(t / 0.012, 1.0)
    sig = (0.65 * np.sin(2.0 * np.pi * 528.0 * t) + 0.35 * np.sin(2.0 * np.pi * 792.0 * t)) * env
    pcm = np.clip(sig * 32767.0 * 0.18, -32767, 32767).astype(np.int16)
    stereo = np.repeat(pcm[:, None], 2, axis=1)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(stereo.tobytes())


def _chunk_words_into_cues(words: list[dict[str, Any]], max_words: int) -> list[dict[str, Any]]:
    cues: list[dict[str, Any]] = []
    for i in range(0, len(words), max_words):
        chunk = words[i : i + max_words]
        if not chunk:
            continue
        cues.append(
            {
                "start": float(chunk[0]["start"]),
                "end": max(float(chunk[0]["start"]) + 0.15, float(chunk[-1]["end"])),
                "text": " ".join(w["word"].strip() for w in chunk if w["word"].strip()),
            }
        )
    return cues


def _transcribe_cues(audio_wav: Path, language: str, max_words_per_line: int) -> tuple[list[dict[str, Any]], str, float]:
    logger.info("Loading faster-whisper model '%s' (%s on CPU)...", config.WHISPER_MODEL_SIZE, config.WHISPER_COMPUTE_TYPE)
    model = WhisperModel(config.WHISPER_MODEL_SIZE, device="cpu", compute_type=config.WHISPER_COMPUTE_TYPE)
    transcribe_kwargs: dict[str, Any] = {"beam_size": 5, "language": language}
    if "word_timestamps" in inspect.signature(model.transcribe).parameters:
        transcribe_kwargs["word_timestamps"] = True

    segments_gen, info = model.transcribe(str(audio_wav), **transcribe_kwargs)
    # faster-whisper returns a generator; materialize it to run transcription.
    segments = list(segments_gen)

    cues: list[dict[str, Any]] = []
    for seg in segments:
        words_raw = getattr(seg, "words", None)
        if words_raw:
            parsed_words = [
                {"word": w.word, "start": float(w.start), "end": float(w.end)}
                for w in words_raw
                if (w.word or "").strip()
            ]
            cues.extend(_chunk_words_into_cues(parsed_words, max_words_per_line))
        else:
            tokens = (seg.text or "").split()
            if not tokens:
                continue
            seg_dur = max(0.2, float(seg.end) - float(seg.start))
            step = seg_dur / len(tokens)
            parsed_words = [
                {
                    "word": tok,
                    "start": float(seg.start) + i * step,
                    "end": float(seg.start) + (i + 1) * step,
                }
                for i, tok in enumerate(tokens)
            ]
            cues.extend(_chunk_words_into_cues(parsed_words, max_words_per_line))

    return cues, str(info.language), float(info.language_probability)


def _write_srt(path: Path, cues: list[dict[str, Any]]) -> None:
    blocks = [
        f"{idx}\n{_fmt_srt_time(c['start'])} --> {_fmt_srt_time(c['end'])}\n{c['text']}\n"
        for idx, c in enumerate(cues, start=1)
        if c["text"].strip()
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")


def _write_ass(path: Path, cues: list[dict[str, Any]], width: int, height: int, font_size: int, margin_v: int) -> None:
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,DejaVu Sans,{font_size},&H00F9F5F1,&H00F8BD38,&H00120B0B,&H800B1220,"
        f"-1,0,0,0,100,100,0,0,1,4,2,2,60,60,{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines: list[str] = []
    for c in cues:
        txt = c["text"].replace("{", "").replace("}", "").replace("\n", " ").strip()
        if not txt:
            continue
        # Subtle fade-in/out keeps captions dynamic and readable on both 9:16 and 16:9.
        styled = f"{{\\fad(60,60)}}{txt.upper() if width < height else txt}"
        lines.append(
            f"Dialogue: 0,{_fmt_ass_time(c['start'])},{_fmt_ass_time(c['end'])},Default,,0,0,0,,{styled}"
        )
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def synthesize_audio_and_subtitles(episode: dict[str, Any], work_dir: Path) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    profile = config.VIDEO_PROFILES[episode["format"]]
    locale_cfg = config.LOCALES_CONFIG[config.ACTIVE_LOCALE]
    voice = locale_cfg["voice"]
    fallback_voice = locale_cfg["fallback_voice"]
    rate = locale_cfg["speech_rate"]

    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    pause_wav = audio_dir / "pause.wav"
    _write_silence_wav(pause_wav, profile.pause_between_segments_s)

    segment_timings: list[dict[str, Any]] = []
    concat_entries: list[str] = []
    cursor = 0.0
    chapters: list[dict[str, str]] = []

    for idx, seg in enumerate(episode["narration_segments"]):
        mp3_path = audio_dir / f"seg_{idx:02d}.mp3"
        wav_path = audio_dir / f"seg_{idx:02d}.wav"
        asyncio.run(_synth_segment_async(seg["text"], mp3_path, voice, fallback_voice, rate))
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(mp3_path), "-ar", "48000", "-ac", "2", str(wav_path)],
            check=True,
            capture_output=True,
        )
        speech_dur = _probe_duration(wav_path)
        is_last = idx == len(episode["narration_segments"]) - 1
        pad_dur = 0.0 if is_last else profile.pause_between_segments_s

        chapters.append({"timestamp": _fmt_chapter_time(cursor), "title": seg["chapter_title"]})
        segment_timings.append(
            {
                "segment_id": seg["segment_id"],
                "visual_cue_id": seg["visual_cue_id"],
                "start": cursor,
                "speech_duration": speech_dur,
                "display_duration": speech_dur + pad_dur,
            }
        )
        concat_entries.append(f"file '{wav_path.name}'")
        if not is_last:
            concat_entries.append(f"file '{pause_wav.name}'")
        cursor += speech_dur + pad_dur

    concat_list = audio_dir / "concat.txt"
    concat_list.write_text("\n".join(concat_entries) + "\n", encoding="utf-8")

    narration_raw = work_dir / "narration_raw.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "concat.txt", "-c", "copy", str(narration_raw)],
        cwd=audio_dir,
        check=True,
        capture_output=True,
    )

    # Normalize loudness for consistent broadcast-safe speech levels (-16 LUFS target).
    narration_norm = work_dir / "narration_norm.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(narration_raw),
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ar", "48000", "-ac", "2", str(narration_norm),
        ],
        check=True,
        capture_output=True,
    )

    total_duration = _probe_duration(narration_norm)
    ambient_wav = work_dir / "ambient_bed.wav"
    chime_wav = work_dir / "chime.wav"
    generate_ambient_bed_wav(ambient_wav, total_duration)
    generate_transition_chime_wav(chime_wav)

    max_words = 4 if episode["format"] == "short_9_16" else 8
    cues, detected_lang, lang_prob = _transcribe_cues(narration_norm, locale_cfg["whisper_lang"], max_words)

    srt_path = work_dir / "captions.srt"
    ass_path = work_dir / "captions.ass"
    _write_srt(srt_path, cues)
    _write_ass(
        ass_path,
        cues,
        profile.width,
        profile.height,
        profile.subtitle_font_size,
        profile.subtitle_margin_v,
    )

    # Keep YouTube chapter rule: first chapter always 00:00.
    if chapters:
        chapters[0]["timestamp"] = "00:00"

    return {
        "segment_timings": segment_timings,
        "total_duration": total_duration,
        "narration_wav": narration_norm,
        "ambient_wav": ambient_wav,
        "chime_wav": chime_wav,
        "srt_path": srt_path,
        "ass_path": ass_path,
        "cue_count": len(cues),
        "whisper_language": detected_lang,
        "whisper_language_prob": round(lang_prob, 3),
        "chapters": chapters,
    }
