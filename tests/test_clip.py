"""
tests/test_clip.py
Tests for Step 3: source whitelist, credit sidecar, scene picking, and 9:16 FFmpeg crop.
"""

import json
import subprocess
import cv2

from clip.crop import crop_to_vertical
from clip.scenes import pick_best_segments
from core.models import Game
from fetch.sources import build_credit_record, is_allowed_source, save_source_sidecar


def test_source_whitelist():
    assert is_allowed_source("https://video.akamai.steamstatic.com/store_trailers/123/movie.mp4") is True
    assert is_allowed_source("https://www.youtube.com/watch?v=abc123") is True
    assert is_allowed_source("https://cdn.pixabay.com/video/sample.mp4") is True

    assert is_allowed_source("https://random-pirate-site.example/trailer.mp4") is False
    assert is_allowed_source("ftp://steamstatic.com/movie.mp4") is False
    assert is_allowed_source("") is False


def test_credit_record_and_sidecar(tmp_path):
    game = Game(game_id="steam:10", name="Demo Game", publisher="Indie Studio")
    url = "https://video.fastly.steamstatic.com/store_trailers/10/movie.mp4"
    credit = build_credit_record(game, url)

    assert credit["publisher"] == "Indie Studio"
    assert credit["source_url"] == url
    assert "Indie Studio" in credit["license_note"]

    media = tmp_path / "steam_10.mp4"
    media.write_bytes(b"fake")
    sidecar = save_source_sidecar(media, credit)
    assert sidecar.exists()
    loaded = json.loads(sidecar.read_text(encoding="utf-8"))
    assert loaded["game_id"] == "steam:10"


def test_pick_segments_and_crop_9x16(tmp_path):
    raw_video = tmp_path / "raw_16x9.mp4"
    # Generate a 10-second 1280x720 synthetic test video with FFmpeg
    gen = subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=10:size=1280x720:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            str(raw_video),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert gen.returncode == 0, gen.stderr

    segments = pick_best_segments(raw_video, min_dur=5.0, max_dur=8.0, top_k=1)
    assert len(segments) == 1
    start_s, end_s = segments[0]
    dur = end_s - start_s
    assert 5.0 <= dur <= 8.0

    out_clip = tmp_path / "clip_9x16.mp4"
    crop_to_vertical(raw_video, out_clip, start_s, dur, width=1080, height=1920, fps=30)
    assert out_clip.exists() and out_clip.stat().st_size > 0

    cap = cv2.VideoCapture(str(out_clip))
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        assert (w, h) == (1080, 1920)
    finally:
        cap.release()
