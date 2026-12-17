"""
tests/test_metadata.py
Tests for Step 5: title formatting (<70 chars, game name first), description
credits & hashtags, Groq metadata generation (with mock & fallback), and thumbnail.
"""

import subprocess
from PIL import Image

from core.models import Game
from edit.thumbnail import generate_thumbnail
from script.metadata import (
    assemble_description,
    build_hashtags,
    format_title,
    generate_metadata,
    refresh_description_hashtags,
)


class _FakeLLMClient:
    def chat_structured(self, prompt: str, system=None) -> list[str]:
        return [
            "Hades II: The Sequel You Cannot Miss!",
            "Why Everyone Is Playing Hades II Right Now",
            "Hades II Releases Soon — First Look",
        ]

    def chat(self, prompt: str, system=None) -> str:
        if "voiceover" in prompt.lower() or "hook" in prompt.lower():
            return "Hades II is finally here on PC, and the combat looks wild!"
        return "Dive back into the underworld in Hades II with brand new weapons and gods."


class _FailingLLMClient:
    def chat_structured(self, prompt: str, system=None) -> list[str]:
        raise RuntimeError("API down")

    def chat(self, prompt: str, system=None) -> str:
        raise RuntimeError("API down")


def test_format_title_rules():
    t1 = format_title("Why Everyone Loves It", "Hades II")
    assert t1.startswith("Hades II")
    assert len(t1) <= 70

    long_raw = "Hades II " + ("Very Long Subtitle " * 6)
    t2 = format_title(long_raw, "Hades II")
    assert t2.startswith("Hades II")
    assert len(t2) <= 70


def test_generate_metadata_with_groq_mock_and_credits():
    game = Game(
        game_id="steam:1145350",
        name="Hades II",
        release_date="2026-12-20",
        platforms="PC",
        price="$29.99",
        publisher="Supergiant Games",
        trailer_url="https://video.akamai.steamstatic.com/hades2.m3u8",
    )
    credit = {
        "publisher": "Supergiant Games",
        "source_url": "https://video.akamai.steamstatic.com/hades2.m3u8",
        "license_note": "Official Steam Store trailer | Publisher: Supergiant Games",
    }

    meta = generate_metadata(game, credit=credit, client=_FakeLLMClient())
    assert len(meta["title_options"]) == 3
    for title in meta["title_options"]:
        assert title.startswith("Hades II")
        assert len(title) <= 70

    assert "combat looks wild" in meta["hook"]
    assert "Publisher: Supergiant Games" in meta["description"]
    assert "Source: https://video.akamai.steamstatic.com/hades2.m3u8" in meta["description"]
    assert "#Gaming #Shorts" in meta["description"]
    assert "Hades II" in meta["tags"]


def test_generate_metadata_fallback_on_error():
    released = Game(
        game_id="steam:1",
        name="Test Game",
        release_date="2020-05-01",
        platforms="PC, PS5",
        publisher="Studio",
    )
    meta = generate_metadata(released, client=_FailingLLMClient())
    assert meta["title"].startswith("Test Game")
    assert len(meta["title"]) <= 70
    assert "Test Game" in meta["hook"]
    assert "2020" not in meta["hook"]
    assert "PC" not in meta["hook"] and "PS5" not in meta["hook"]
    assert "is releasing" not in meta["hook"].lower()
    assert "is launching" not in meta["hook"].lower()
    assert "#Gaming #Shorts" in meta["description"]


def test_generate_thumbnail(tmp_path):
    mp4 = tmp_path / "short.mp4"
    res = subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=2:size=1080x1920:rate=30",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(mp4),
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert res.returncode == 0, res.stderr

    game = Game(game_id="steam:1", name="Hades II")
    thumb = tmp_path / "thumb.jpg"
    generate_thumbnail(mp4, game, thumb)
    assert thumb.exists() and thumb.stat().st_size > 0
    with Image.open(thumb) as im:
        assert im.size == (1080, 1920)


def test_hashtags_rules_and_refresh_before_upload():
    # With genre, upcoming at scheduled date, strips spaces/symbols, no duplicates
    tags_upcoming = build_hashtags(
        "Path of Exile 2!",
        genres="Action RPG, Hack and Slash",
        release_date="2026-12-25",
        scheduled_at="2026-12-20T13:30:00Z",
    )
    assert tags_upcoming == "#PathofExile2 #ActionRPG #UpcomingGames #Gaming #Shorts"

    # Without genre -> omit genre completely, never guess
    tags_no_genre = build_hashtags(
        "Gaming",
        genres=None,
        release_date="2026-12-15",
        scheduled_at="2026-12-20T13:30:00Z",
    )
    # Also verifies #Gaming isn't duplicated when game_name == "Gaming"
    assert tags_no_genre == "#Gaming #NewGames #Shorts"

    # Refresh description hashtags when scheduled date moves past release_date
    desc = "Great game.\n\n#HadesII #Roguelike #UpcomingGames #Gaming #Shorts"
    refreshed = refresh_description_hashtags(
        desc,
        game_name="Hades II",
        genres="Roguelike",
        release_date="2026-12-18",
        scheduled_at="2026-12-19T13:30:00Z",
    )
    assert refreshed.endswith("#HadesII #Roguelike #NewGames #Gaming #Shorts")
    assert "#UpcomingGames" not in refreshed
