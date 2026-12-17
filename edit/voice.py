"""
edit/voice.py
Free voiceover synthesis using edge-tts (sentence-by-sentence with 0.3s pauses)
or Piper offline TTS, with Whisper/WordBoundary captions and FFmpeg mastering.
"""

import asyncio
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Optional

import edge_tts

from core.config import cfg
from core.logger import get_logger
from core.models import Game
from edit.captions import (
    align_script_to_timings,
    build_ass_captions,
    extract_whisper_word_timings,
    split_sentences,
)

from review.telegram_bot import send_alert_sync

log = get_logger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def build_voiceover_text(game: Game, template_str: str | None = None) -> str:
    """Format a short voiceover line from game metadata (fallback helper)."""
    tpl = template_str or "{name} is releasing {release_phrase} on {platforms}. {price_phrase}"
    release_phrase = f"on {game.release_date}" if game.release_date else "soon"
    platforms = game.platforms or "PC"
    price_phrase = (
        f"Available for {game.price}."
        if game.price and game.price.lower() != "free"
        else ("Free to play." if game.price else "Check it out now.")
    )
    return tpl.format(
        name=game.name,
        release_phrase=release_phrase,
        platforms=platforms,
        price_phrase=price_phrase,
    ).strip()


def get_audio_duration(audio_path: Path) -> float:
    """Return audio duration in seconds via ffprobe."""
    res = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=_NO_WINDOW,
    )
    try:
        return max(0.0, float(res.stdout.strip()))
    except ValueError:
        return 0.0


async def _run_edge_tts_sentence(
    text: str,
    output_path: Path,
    voice: str,
    rate: str = "+3%",
    pitch: str = "+0Hz",
) -> list[dict]:
    last_exc: Optional[Exception] = None
    for attempt in range(1, 4):
        boundary_mode = "WordBoundary" if attempt == 1 else "SentenceBoundary"
        try:
            kwargs = {"voice": voice, "boundary": boundary_mode}
            if rate and rate not in ("+0%", "0%"):
                kwargs["rate"] = rate
            if pitch and pitch not in ("+0Hz", "0Hz"):
                kwargs["pitch"] = pitch
            communicate = edge_tts.Communicate(text=text, **kwargs)
            word_events: list[dict] = []
            with open(output_path, "wb") as f:
                async for chunk in communicate.stream():
                    ctype = chunk.get("type")
                    if ctype == "audio":
                        f.write(chunk["data"])
                    elif ctype == "WordBoundary":
                        word_events.append(
                            {
                                "offset_s": float(chunk["offset"]) / 10_000_000.0,
                                "duration_s": float(chunk["duration"]) / 10_000_000.0,
                                "text": chunk.get("text", ""),
                            }
                        )
            if output_path.exists() and output_path.stat().st_size > 0:
                return word_events
        except Exception as exc:
            last_exc = exc
            log.warning("edge-tts attempt %d/3 (%s) failed: %s", attempt, boundary_mode, exc)
            await asyncio.sleep(2.0 * attempt)

    if last_exc is not None:
        raise last_exc
    return []


def _join_sentences_with_pauses(
    part_files: list[Path],
    output_path: Path,
    pause_sec: float = 0.3,
) -> None:
    """Join sentence MP3s with `pause_sec` silent gaps using FFmpeg."""
    if len(part_files) == 1:
        part_files[0].replace(output_path)
        return

    with tempfile.TemporaryDirectory(dir=output_path.parent) as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        silence_file = tmp_dir / "silence.mp3"
        if pause_sec > 0:
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                    "-t", f"{pause_sec:.2f}",
                    "-c:a", "libmp3lame", "-b:a", "96k",
                    str(silence_file),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
                creationflags=_NO_WINDOW,
            )

        list_file = tmp_dir / "concat.txt"
        lines: list[str] = []
        for idx, pf in enumerate(part_files):
            lines.append(f"file '{pf.resolve().as_posix()}'")
            if pause_sec > 0 and idx < len(part_files) - 1:
                lines.append(f"file '{silence_file.resolve().as_posix()}'")
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        res = subprocess.run(
            [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", str(list_file), "-c:a", "libmp3lame", "-b:a", "128k",
                str(output_path),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=_NO_WINDOW,
        )
        if res.returncode != 0 or not output_path.exists():
            raise RuntimeError(f"FFmpeg audio concat failed: {res.stderr[-400:].strip()}")


def _master_voiceover(audio_path: Path) -> None:
    """Apply broadcast EQ, compression, and -14 LUFS loudness normalization."""
    tmp_path = audio_path.with_suffix(".mastered" + audio_path.suffix)
    af = (
        "highpass=f=85,"
        "acompressor=threshold=-18dB:ratio=3:attack=5:release=60,"
        "loudnorm=I=-14:TP=-1.5:LRA=7"
    )
    res = subprocess.run(
        ["ffmpeg", "-y", "-i", str(audio_path), "-af", af, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=_NO_WINDOW,
    )
    if res.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
        tmp_path.replace(audio_path)
    else:
        tmp_path.unlink(missing_ok=True)
        log.debug("Voiceover mastering skipped: %s", res.stderr[-200:].strip())


def split_text_chunks(text: str, max_chars: int = 195) -> list[str]:
    """Split text into chunks strictly under `max_chars` (at sentence/word boundaries)."""
    chunks: list[str] = []
    for sent in split_sentences(text) or [text.strip()]:
        if len(sent) <= max_chars:
            if sent:
                chunks.append(sent)
            continue
        current = ""
        for word in sent.split():
            candidate = f"{current} {word}".strip() if current else word
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = word[:max_chars]
        if current:
            chunks.append(current)
    return chunks


def _synthesize_groq_orpheus(
    text: str,
    output_path: Path,
    *,
    groq_client=None,
) -> bool:
    """Fallback 1: Groq Orpheus neural TTS, chunked <200 chars per request and joined."""
    if groq_client is None and not cfg.groq_api_key:
        return False
    try:
        from groq import Groq

        client = groq_client or Groq(api_key=cfg.groq_api_key)
        chunks = split_text_chunks(text, max_chars=195)
        if not chunks:
            return False

        with tempfile.TemporaryDirectory(dir=output_path.parent) as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            wav_parts: list[Path] = []
            for idx, chunk_text in enumerate(chunks):
                wav_part = tmp_dir / f"orpheus_{idx}.wav"
                resp = client.audio.speech.create(
                    model="canopylabs/orpheus-v1-english",
                    voice="troy",
                    input=chunk_text,
                    response_format="wav",
                )
                resp.write_to_file(str(wav_part))
                wav_parts.append(wav_part)

            list_file = tmp_dir / "orpheus_concat.txt"
            list_file.write_text(
                "\n".join(f"file '{p.resolve().as_posix()}'" for p in wav_parts) + "\n",
                encoding="utf-8",
            )
            subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                    "-i", str(list_file), "-c:a", "libmp3lame", "-b:a", "128k",
                    str(output_path),
                ],
                capture_output=True, text=True, timeout=60, check=True, creationflags=_NO_WINDOW,
            )
        return output_path.exists() and output_path.stat().st_size > 0
    except Exception as exc:
        log.warning("Groq Orpheus TTS fallback unavailable: %s", exc)
        return False


def _synthesize_windows_sapi(text: str, output_path: Path) -> bool:
    """Fallback 2: Built-in Windows offline SAPI5 speech synthesizer (never rate-limits)."""
    wav_tmp = output_path.with_suffix(".sapi.wav")
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Rate = 1; "
        f"$s.SetOutputToWaveFile('{str(wav_tmp).replace(chr(39), chr(39)*2)}'); "
        f"$s.Speak([Console]::In.ReadToEnd()); "
        "$s.Dispose()"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            input=text, text=True, capture_output=True, timeout=60, creationflags=_NO_WINDOW,
        )
        if res.returncode != 0 or not wav_tmp.exists():
            return False
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(wav_tmp), "-c:a", "libmp3lame", "-b:a", "128k", str(output_path)],
            capture_output=True, text=True, timeout=60, check=True, creationflags=_NO_WINDOW,
        )
        wav_tmp.unlink(missing_ok=True)
        return output_path.exists() and output_path.stat().st_size > 0
    except Exception as exc:
        log.warning("Windows SAPI5 TTS fallback failed: %s", exc)
        return False


def _evenly_timed_sentence_groups(sentences: list[str], total_dur: float) -> list[list[dict]]:
    """Build sentence-isolated word timings proportionally when WordBoundary is absent."""
    all_words = sum(len(s.split()) for s in sentences)
    if all_words == 0 or total_dur <= 0:
        return []
    sec_per_word = total_dur / all_words
    groups: list[list[dict]] = []
    t = 0.0
    for sent in sentences:
        words = [w for w in sent.split() if w]
        ev = []
        for w in words:
            ev.append({"offset_s": t, "duration_s": max(0.15, sec_per_word), "text": w})
            t += sec_per_word
        if ev:
            groups.append(ev)
    return groups


def synthesize_voiceover(
    text: str,
    output_path: Path,
    engine: str | None = None,
    captions_path: Optional[Path] = None,
    voice: Optional[str] = None,
) -> Path:
    """
    Generate speech audio sentence-by-sentence with 0.3s pauses at `output_path`.
    When `captions_path` is provided, writes word-timed `.ass` captions using
    script words + Whisper timings (if installed) or per-sentence WordBoundary timings.
    """
    selected = (engine or cfg.voice_engine or "edge-tts").lower()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if selected == "piper":
        log.info("Synthesizing voiceover with Piper (%s) -> %s", cfg.piper_model, output_path.name)
        res = subprocess.run(
            ["piper", "--model", cfg.piper_model, "--output_file", str(output_path)],
            input=text,
            text=True,
            capture_output=True,
            timeout=60,
        )
        if res.returncode != 0 or not output_path.exists():
            raise RuntimeError(f"Piper TTS failed: {res.stderr.strip()}")
        _master_voiceover(output_path)
        if captions_path is not None and cfg.captions_enabled:
            whisper_timings = extract_whisper_word_timings(output_path, model_size=cfg.captions_model)
            groups = align_script_to_timings(text, whisper_timings)
            build_ass_captions(groups, captions_path)
        return output_path

    chosen_voice = voice or cfg.edge_tts_voice
    sentences = split_sentences(text) or [text.strip()]
    pause_sec = float(cfg.sentence_pause_sec)

    log.info(
        "Synthesizing %d sentence(s) with edge-tts (%s, rate=%s, pitch=%s) -> %s",
        len(sentences),
        chosen_voice,
        cfg.voice_rate,
        cfg.voice_pitch,
        output_path.name,
    )

    sentence_groups: list[list[dict]] = []
    edge_ok = False
    try:
        with tempfile.TemporaryDirectory(dir=output_path.parent) as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            part_files: list[Path] = []
            elapsed_s = 0.0

            for idx, sent in enumerate(sentences):
                if idx > 0:
                    time.sleep(1.0)
                part_path = tmp_dir / f"sent_{idx}.mp3"
                events = asyncio.run(
                    _run_edge_tts_sentence(
                        sent,
                        part_path,
                        chosen_voice,
                        rate=cfg.voice_rate,
                        pitch=cfg.voice_pitch,
                    )
                )
                part_files.append(part_path)
                part_dur = get_audio_duration(part_path)

                sent_words = [w for w in sent.split() if w]
                shifted_events: list[dict] = []
                for w_idx, w_str in enumerate(sent_words):
                    if w_idx < len(events):
                        ev = events[w_idx]
                        shifted_events.append(
                            {
                                "offset_s": elapsed_s + float(ev["offset_s"]),
                                "duration_s": float(ev["duration_s"]),
                                "text": w_str,
                            }
                        )
                if shifted_events:
                    sentence_groups.append(shifted_events)
                elapsed_s += part_dur + (pause_sec if idx < len(sentences) - 1 else 0.0)

            _join_sentences_with_pauses(part_files, output_path, pause_sec=pause_sec)
            edge_ok = output_path.exists() and output_path.stat().st_size > 0
    except Exception as exc:
        log.warning("edge-tts failed (%s) — trying fallback TTS.", exc)

    if not edge_ok:
        # Discard any partial edge-tts timings from earlier sentences
        sentence_groups = []
        if _synthesize_groq_orpheus(text, output_path):
            log.info("Synthesized voiceover via Groq Orpheus fallback -> %s", output_path.name)
            send_alert_sync("⚠️ edge-tts failed — used Groq Orpheus backup voiceover.")
        elif _synthesize_windows_sapi(text, output_path):
            log.info("Synthesized voiceover via Windows SAPI5 offline fallback -> %s", output_path.name)
            send_alert_sync("⚠️ edge-tts failed — used Windows SAPI5 offline backup voiceover.")
        else:
            raise RuntimeError("All TTS engines failed (edge-tts, Groq Orpheus, Windows SAPI5).")

    _master_voiceover(output_path)

    if captions_path is not None and cfg.captions_enabled:
        whisper_timings = extract_whisper_word_timings(output_path, model_size=cfg.captions_model)
        if whisper_timings:
            groups = align_script_to_timings(text, whisper_timings)
            build_ass_captions(groups, captions_path)
            log.info("Generated Whisper-timed captions -> %s", captions_path.name)
        elif sentence_groups:
            build_ass_captions(sentence_groups, captions_path)
            log.info("Generated sentence-isolated captions -> %s", captions_path.name)
        else:
            groups = _evenly_timed_sentence_groups(sentences, get_audio_duration(output_path))
            if groups:
                build_ass_captions(groups, captions_path)
                log.info("Generated fallback sentence captions -> %s", captions_path.name)

    return output_path
