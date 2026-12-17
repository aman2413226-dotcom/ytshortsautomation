"""
edit/voice.py
Free voiceover synthesis using edge-tts (default) or Piper offline TTS,
with FFmpeg broadcast mastering (EQ + compression + loudness normalization).
"""

import asyncio
from pathlib import Path
import subprocess

import edge_tts

from core.config import cfg
from core.logger import get_logger
from core.models import Game

log = get_logger(__name__)


def build_voiceover_text(game: Game, template_str: str | None = None) -> str:
    """Format a short, punchy voiceover line from game metadata."""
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


async def _run_edge_tts(
    text: str,
    output_path: Path,
    voice: str,
    rate: str = "+10%",
    pitch: str = "+2Hz",
) -> None:
    communicate = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate=rate,
        pitch=pitch,
    )
    await communicate.save(str(output_path))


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
    )
    if res.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
        tmp_path.replace(audio_path)
    else:
        tmp_path.unlink(missing_ok=True)
        log.debug("Voiceover mastering skipped: %s", res.stderr[-200:].strip())


def synthesize_voiceover(
    text: str,
    output_path: Path,
    engine: str | None = None,
) -> Path:
    """
    Generate speech audio at `output_path` using the configured TTS engine.
    Supports 'edge-tts' (default) and 'piper'.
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
        return output_path

    # Default: edge-tts with Shorts pacing & pitch
    log.info(
        "Synthesizing voiceover with edge-tts (%s, rate=%s, pitch=%s) -> %s",
        cfg.edge_tts_voice,
        cfg.voice_rate,
        cfg.voice_pitch,
        output_path.name,
    )
    asyncio.run(
        _run_edge_tts(
            text,
            output_path,
            cfg.edge_tts_voice,
            rate=cfg.voice_rate,
            pitch=cfg.voice_pitch,
        )
    )
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"edge-tts produced empty file: {output_path}")
    _master_voiceover(output_path)
    return output_path
