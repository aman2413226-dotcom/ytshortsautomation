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


def test_main_clip_command_mocked(tmp_path, monkeypatch):
    from core.config import cfg
    from core.models import VideoStatus
    from core.queue import VideoQueue
    from discover.ranker import save_games_to_db
    import fetch.downloader as dl_mod
    import clip.scenes as scenes_mod
    import clip.crop as crop_mod
    import main as main_mod

    db_file = tmp_path / "clip_cli.sqlite"
    monkeypatch.setattr(cfg, "db_path", db_file)
    monkeypatch.setattr(cfg, "data_dir", tmp_path)

    q = VideoQueue(db_path=db_file, max_stock=30)
    save_games_to_db(
        [
            Game(
                game_id="steam:777",
                name="Mocked Game",
                trailer_url="https://video.akamai.steamstatic.com/mock.m3u8",
                publisher="Mock Studio",
                score=0.9,
            )
        ],
        db_path=db_file,
    )

    fake_raw = tmp_path / "raw" / "steam_777.mp4"
    fake_raw.parent.mkdir(parents=True, exist_ok=True)
    fake_raw.write_bytes(b"raw")

    monkeypatch.setattr(
        dl_mod,
        "download_trailer",
        lambda game: (
            fake_raw,
            {
                "source_url": game.trailer_url,
                "publisher": game.publisher,
                "license_note": "Official Steam Store trailer",
            },
        ),
    )
    monkeypatch.setattr(scenes_mod, "pick_best_segments", lambda p, top_k=1: [(1.0, 7.0)])
    monkeypatch.setattr(
        crop_mod,
        "crop_to_vertical",
        lambda inp, out, start, dur: (out.parent.mkdir(parents=True, exist_ok=True), out.write_bytes(b"clip")) and out,
    )

    rc = main_mod.main(["clip", "--game-id", "steam:777"])
    assert rc == 0
    videos = q.list_videos()
    assert len(videos) == 1
    assert videos[0].status == VideoStatus.CLIPPED
    assert videos[0].publisher == "Mock Studio"
