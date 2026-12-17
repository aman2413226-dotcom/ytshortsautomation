"""
tests/test_render.py
Tests for Step 4: template loading, Pillow overlay generation, voiceover text,
FFmpeg Short rendering with audio mixing, and raw file cleanup.
"""

from datetime import date
import subprocess
import cv2
from PIL import Image

from clip.scenes import pick_cuts_for_duration
from core.models import Game
from edit.captions import align_script_to_timings, build_ass_captions, split_sentences
from edit.renderer import (
    _format_short_date,
    _resolve_badge_text,
    build_overlay_image,
    load_template,
    render_short,
)
from edit.voice import build_voiceover_text


def test_short_date_and_out_now_badge():
    assert _format_short_date("2026-12-14") == "Dec 14"
    assert _format_short_date("2026-01-05") == "Jan 5"

    tpl = load_template("weekly_releases")
    released = Game(game_id="igdb:1", name="Released Game", release_date="2020-01-01")
    upcoming = Game(game_id="igdb:2", name="Future Game", release_date="2099-01-05")
    assert _resolve_badge_text(released, tpl, today=date(2026, 12, 17)) == "OUT NOW"
    assert _resolve_badge_text(upcoming, tpl, today=date(2026, 12, 17)) == "OUT JAN 5"


def test_build_ass_captions(tmp_path):
    events = [
        {"offset_s": 0.0, "duration_s": 0.3, "text": "Stop"},
        {"offset_s": 0.3, "duration_s": 0.4, "text": "scrolling"},
        {"offset_s": 0.7, "duration_s": 0.3, "text": "right"},
        {"offset_s": 1.0, "duration_s": 0.4, "text": "now!"},
    ]
    ass_path = tmp_path / "subs.ass"
    res = build_ass_captions(events, ass_path, words_per_chunk=2)
    assert res == ass_path and ass_path.exists()
    content = ass_path.read_text(encoding="utf-8")
    assert "Dialogue: 0," in content
    assert "Stop scrolling" in content
    assert "right now!" in content


def test_captions_never_join_two_sentences(tmp_path):
    script = "Path of Exile 2 hits hard. It's fast and brutal. Would you play it?"
    assert len(split_sentences(script)) == 3

    # Simulate Whisper timings with misspelled words -> script words must win
    whisper_timings = [
        {"offset_s": i * 0.25, "duration_s": 0.2, "text": f"asr{i}"}
        for i in range(14)
    ]
    groups = align_script_to_timings(script, whisper_timings)
    assert len(groups) == 3

    ass_path = tmp_path / "isolated.ass"
    build_ass_captions(groups, ass_path, words_per_chunk=3)
    dialogues = [
        ln for ln in ass_path.read_text(encoding="utf-8").splitlines()
        if ln.startswith("Dialogue:")
    ]
    # Sentence 1 has 6 words -> 2 chunks; Sentence 2 has 4 words -> 2 chunks; Sentence 3 has 4 words -> 2 chunks
    assert len(dialogues) == 6
    assert any("Path of Exile" in d for d in dialogues)
    # Last word of sentence 1 ('hard.') must never be on the same line as first word of sentence 2 ("It's")
    for d in dialogues:
        assert not ("hard." in d and "It's" in d)
        assert not ("brutal." in d and "Would" in d)


def test_captions_align_next_gen_numbers_and_missed_words(tmp_path):
    script = "This next-gen sequel has 100 bosses. You'll love part 2!"
    # Whisper splits "next-gen" -> "next", "gen"; misses "has"; transcribes "100" as "one hundred"
    whisper = [
        {"offset_s": 0.0, "duration_s": 0.2, "text": "This"},
        {"offset_s": 0.2, "duration_s": 0.2, "text": "next"},
        {"offset_s": 0.4, "duration_s": 0.2, "text": "gen"},
        {"offset_s": 0.6, "duration_s": 0.3, "text": "sequel"},
        # "has" missed by Whisper
        {"offset_s": 1.1, "duration_s": 0.2, "text": "one"},
        {"offset_s": 1.3, "duration_s": 0.2, "text": "hundred"},
        {"offset_s": 1.5, "duration_s": 0.3, "text": "bosses"},
        {"offset_s": 2.1, "duration_s": 0.3, "text": "You'll"},
        {"offset_s": 2.4, "duration_s": 0.2, "text": "love"},
        {"offset_s": 2.6, "duration_s": 0.2, "text": "part"},
        {"offset_s": 2.8, "duration_s": 0.3, "text": "2"},
    ]
    groups = align_script_to_timings(script, whisper)
    assert len(groups) == 2

    flat = [w for g in groups for w in g]
    assert [w["text"] for w in flat] == [
        "This", "next-gen", "sequel", "has", "100", "bosses.",
        "You'll", "love", "part", "2!",
    ]
    # Times must remain strictly increasing
    offsets = [w["offset_s"] for w in flat]
    assert offsets == sorted(offsets)
    assert all(offsets[i] < offsets[i + 1] for i in range(len(offsets) - 1))


def test_groq_orpheus_chunks_under_200_chars(tmp_path):
    from unittest.mock import MagicMock
    from edit.voice import _synthesize_groq_orpheus, split_text_chunks

    long_script = (
        "This first sentence introduces a massive open-world survival adventure with base building and dynamic weather across huge biomes. "
        "The second sentence is even longer and includes a single oversized clause with many descriptive words about crafting weapons, trading with townsfolk, exploring dungeons, and surviving nightly raids without stopping. "
        "Would you play it?"
    )
    chunks = split_text_chunks(long_script, max_chars=195)
    assert len(chunks) >= 3
    assert all(len(c) < 200 for c in chunks)

    # Create a tiny valid WAV payload to return from mocked Groq client
    wav_sample = tmp_path / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4", str(wav_sample)],
        capture_output=True, text=True, timeout=30, check=True,
    )
    wav_bytes = wav_sample.read_bytes()

    sent_inputs: list[str] = []
    fake_client = MagicMock()

    def _create_speech(**kwargs):
        sent_inputs.append(kwargs["input"])
        resp = MagicMock()
        resp.write_to_file = lambda p: open(p, "wb").write(wav_bytes)
        return resp

    fake_client.audio.speech.create.side_effect = _create_speech
    out_mp3 = tmp_path / "joined.mp3"
    ok = _synthesize_groq_orpheus(long_script, out_mp3, groq_client=fake_client)
    assert ok is True
    assert out_mp3.exists() and out_mp3.stat().st_size > 0
    assert len(sent_inputs) == len(chunks)
    assert all(len(s) < 200 for s in sent_inputs)


def test_backup_voice_discards_partial_timings_and_alerts(tmp_path, monkeypatch):
    from edit import voice as voice_mod
    from core.config import cfg

    alerts: list[str] = []
    monkeypatch.setattr(voice_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)
    monkeypatch.setattr(cfg, "captions_enabled", True)

    calls = {"n": 0}

    async def _flaky_edge(sent, part_path, chosen_voice, rate="+3%", pitch="+0Hz"):
        calls["n"] += 1
        if calls["n"] == 1:
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5",
                 "-c:a", "libmp3lame", str(part_path)],
                capture_output=True, text=True, timeout=30, check=True,
            )
            return [{"offset_s": 0.0, "duration_s": 0.2, "text": "First"}]
        raise RuntimeError("1006 disconnect on second sentence")

    monkeypatch.setattr(voice_mod, "_run_edge_tts_sentence", _flaky_edge)

    def _fake_orpheus(text, output_path, **kwargs):
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=2.0",
             "-c:a", "libmp3lame", str(output_path)],
            capture_output=True, text=True, timeout=30, check=True,
        )
        return True

    monkeypatch.setattr(voice_mod, "_synthesize_groq_orpheus", _fake_orpheus)

    out_mp3 = tmp_path / "voice.mp3"
    ass_path = tmp_path / "subs.ass"
    voice_mod.synthesize_voiceover(
        "First sentence here. Second sentence follows!",
        out_mp3,
        captions_path=ass_path,
    )

    assert len(alerts) == 1
    assert "backup voiceover" in alerts[0].lower()
    ass_text = ass_path.read_text(encoding="utf-8")
    assert "First sentence here." in ass_text
    assert "Second sentence follows!" in ass_text


def test_pick_cuts_for_duration(tmp_path):
    raw = tmp_path / "trailer.mp4"
    gen = subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=25:size=640x360:rate=30",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(raw),
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert gen.returncode == 0, gen.stderr
    cuts = pick_cuts_for_duration(raw, target_duration=18.0, min_cuts=5, max_cuts=7)
    assert 5 <= len(cuts) <= 7
    total = sum(e - s for s, e in cuts)
    assert 15.0 <= total <= 21.0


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
