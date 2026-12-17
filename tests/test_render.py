"""
tests/test_render.py
Tests for Step 4: template loading, Pillow overlay generation, voiceover text,
FFmpeg Short rendering with audio mixing, and raw file cleanup.
"""

import subprocess
import cv2
from PIL import Image

from core.models import Game
from edit.renderer import build_overlay_image, load_template, render_short
from edit.voice import build_voiceover_text


def test_load_template_and_voiceover_text():
    tpl = load_template("weekly_releases")
    assert tpl["name"] == "weekly_releases"
    assert tpl["layout"]["width"] == 1080
    assert tpl["layout"]["height"] == 1920

    game = Game(
        game_id="steam:101",
        name="Elden Ring: Nightreign",
        release_date="2026-12-20",
        platforms="PC, PS5",
        price="$39.99",
        publisher="Bandai Namco",
    )
    text = build_voiceover_text(game, tpl.get("voiceover_template"))
    assert "Elden Ring: Nightreign" in text
    assert "2026-12-20" in text
    assert "$39.99" in text


def test_build_overlay_image(tmp_path):
    tpl = load_template("weekly_releases")
    game = Game(
        game_id="steam:102",
        name="Hollow Knight: Silksong",
        release_date="2026-12-25",
        platforms="PC",
        price="$24.99",
        publisher="Team Cherry",
    )
    png = tmp_path / "overlay.png"
    build_overlay_image(game, tpl, png)
    assert png.exists()

    with Image.open(png) as im:
        assert im.size == (1080, 1920)
        assert im.mode == "RGBA"


def test_render_short_with_voice_music_and_raw_cleanup(tmp_path):
    clip_path = tmp_path / "clip.mp4"
    voice_path = tmp_path / "voice.wav"
    music_path = tmp_path / "music.wav"
    raw_path = tmp_path / "raw_download.mp4"
    raw_path.write_bytes(b"raw trailer bytes")

    # 1. Synthetic 6s 1080x1920 clip
    r1 = subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=6:size=1080x1920:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=220:duration=6",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            str(clip_path),
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert r1.returncode == 0, r1.stderr

    # 2. Synthetic 4s voiceover WAV and 6s music WAV
    r2 = subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(voice_path)],
        capture_output=True, text=True, timeout=30,
    )
    assert r2.returncode == 0, r2.stderr
    r3 = subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=6", str(music_path)],
        capture_output=True, text=True, timeout=30,
    )
    assert r3.returncode == 0, r3.stderr

    game = Game(
        game_id="steam:103",
        name="Hades II",
        release_date="2026-12-18",
        platforms="PC",
        price="$29.99",
        publisher="Supergiant Games",
    )
    out_mp4 = tmp_path / "final_short.mp4"

    render_short(
        clip_path,
        game,
        out_mp4,
        template_name="weekly_releases",
        voice_path=voice_path,
        music_path=music_path,
        raw_path=raw_path,
    )

    assert out_mp4.exists() and out_mp4.stat().st_size > 0
    assert not raw_path.exists()  # Raw download must be deleted after render

    cap = cv2.VideoCapture(str(out_mp4))
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        assert (w, h) == (1080, 1920)
    finally:
        cap.release()
