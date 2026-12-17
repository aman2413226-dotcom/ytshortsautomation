"""
script/metadata.py
Generates and formats YouTube Shorts titles (<70 chars, game name first),
voiceover hooks, descriptions with auto-credits & hashtags, and tags.
"""

from datetime import date, datetime, timezone
import re
from typing import Any, Optional

from core.config import cfg
from core.logger import get_logger
from core.models import Game
from script.ollama_client import LLMClient, get_client
from script.prompts import (
    build_description_prompt,
    build_hook_prompt,
    build_titles_prompt,
)

log = get_logger(__name__)


def format_title(raw_title: str, game_name: str, max_len: int = 70) -> str:
    """Ensure title starts with `game_name` and fits within `max_len` chars."""
    cleaned = raw_title.strip().strip('"').strip("'")
    if not cleaned:
        cleaned = f"{game_name} — New Gameplay Preview"

    if not cleaned.lower().startswith(game_name.lower()):
        cleaned = f"{game_name}: {cleaned}"

    if len(cleaned) <= max_len:
        return cleaned

    cut = cleaned[: max_len - 1].rsplit(" ", 1)[0].rstrip(" -:|,.")
    if not cut or len(cut) < len(game_name):
        return cleaned[:max_len]
    return f"{cut}…"


def build_tags(game: Game) -> str:
    """Build comma-separated YouTube tags."""
    candidates = ["Shorts", "Gaming", "YouTubeShorts", "UpcomingGames", game.name]
    if game.publisher:
        candidates.append(game.publisher)
    if game.platforms:
        for p in game.platforms.split(","):
            if p.strip():
                candidates.append(p.strip())

    seen: set[str] = set()
    unique: list[str] = []
    for tag in candidates:
        norm = tag.strip()
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            unique.append(norm)
    return ",".join(unique)


def _clean_hashtag(raw: str) -> str:
    """Strip spaces and symbols so only alphanumeric characters remain."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "", raw or "")
    return f"#{cleaned}" if cleaned else ""


def build_hashtags(
    game_name: str,
    genres: Optional[str] = None,
    release_date: Optional[str] = None,
    scheduled_at: Optional[datetime | str] = None,
) -> str:
    """
    Build deduplicated hashtags:
    #GameName, main #Genre (if known), #NewGames or #UpcomingGames, #Gaming, #Shorts.
    """
    tags: list[str] = []
    game_tag = _clean_hashtag(game_name)
    if game_tag:
        tags.append(game_tag)

    if genres:
        main_genre = genres.split(",")[0].strip()
        genre_tag = _clean_hashtag(main_genre)
        if genre_tag:
            tags.append(genre_tag)

    # Determine #UpcomingGames vs #NewGames from the scheduled publish date
    if isinstance(scheduled_at, str) and scheduled_at:
        sched_date = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00")).date()
    elif isinstance(scheduled_at, datetime):
        sched_date = scheduled_at.date()
    else:
        sched_date = datetime.now(timezone.utc).date()

    is_upcoming = False
    if release_date:
        try:
            is_upcoming = date.fromisoformat(release_date[:10]) > sched_date
        except ValueError:
            is_upcoming = False

    tags.append("#UpcomingGames" if is_upcoming else "#NewGames")
    tags.append("#Gaming")
    tags.append("#Shorts")

    seen: set[str] = set()
    unique: list[str] = []
    for t in tags:
        low = t.lower()
        if low not in seen:
            seen.add(low)
            unique.append(t)
    return " ".join(unique)


def refresh_description_hashtags(
    description: str,
    *,
    game_name: str,
    genres: Optional[str] = None,
    release_date: Optional[str] = None,
    scheduled_at: Optional[datetime | str] = None,
) -> str:
    """Update the trailing hashtag line in `description` for the scheduled publish date."""
    new_tags = build_hashtags(
        game_name,
        genres=genres,
        release_date=release_date,
        scheduled_at=scheduled_at,
    )
    lines = (description or "").rstrip().splitlines()
    if lines and lines[-1].strip().startswith("#"):
        lines[-1] = new_tags
    else:
        if lines:
            lines.append("")
        lines.append(new_tags)
    return "\n".join(lines).strip()


def assemble_description(
    ai_summary: str,
    game: Game,
    credit: Optional[dict[str, str]] = None,
    scheduled_at: Optional[datetime | str] = None,
) -> str:
    """Combine AI summary with mandatory source credits and hashtags."""
    publisher = (credit or {}).get("publisher") or game.publisher or "Unknown Publisher"
    source_url = (credit or {}).get("source_url") or game.trailer_url or "N/A"
    license_note = (credit or {}).get("license_note") or "Official game trailer"

    hashtags = build_hashtags(
        game.name,
        genres=game.genres,
        release_date=game.release_date,
        scheduled_at=scheduled_at,
    )

    parts = [
        ai_summary.strip(),
        "",
        "── Credits ──",
        f"Game: {game.name}",
        f"Publisher: {publisher}",
        f"Source: {source_url}",
        f"License: {license_note}",
        "",
        hashtags,
    ]
    return "\n".join(parts).strip()


def _fallback_hook(game: Game, *, today: Optional[date] = None) -> str:
    """Deterministic spoken fallback with no dates/platforms and accurate release tense."""
    ref = today or datetime.now(timezone.utc).date()
    is_released = False
    if game.release_date:
        try:
            is_released = date.fromisoformat(game.release_date[:10]) <= ref
        except ValueError:
            is_released = False
    if is_released:
        return (
            f"{game.name} is playable right now! "
            "Jump in and see what makes it stand out. Would you try it?"
        )
    return (
        f"Keep an eye on {game.name}. "
        "It's shaping up to be one worth watching. Would you play it?"
    )


def generate_metadata(
    game: Game,
    *,
    template_name: str = "weekly_releases",
    credit: Optional[dict[str, str]] = None,
    client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    """
    Generate 3 title options, a spoken hook, description, and tags using Groq.
    Falls back to deterministic templates if Groq is unavailable.
    """
    llm = client
    if llm is None:
        try:
            llm = get_client()
        except Exception as exc:
            log.warning("Groq client unavailable (%s) — using fallback metadata.", exc)

    title_options: list[str] = []
    hook = ""
    summary = ""

    if llm is not None:
        try:
            raw_titles = llm.chat_structured(
                build_titles_prompt(game, template_name, count=cfg.num_title_options)
            )
            title_options = [
                format_title(t, game.name) for t in raw_titles[: cfg.num_title_options]
            ]
            hook = llm.chat(build_hook_prompt(game, template_name)).strip().strip('"')
            summary = llm.chat(build_description_prompt(game, template_name)).strip()
        except Exception as exc:
            log.warning("Groq generation failed (%s) — using fallback metadata.", exc)

    if not title_options:
        title_options = [
            format_title(f"{game.name} — Release Spotlight", game.name),
            format_title(f"{game.name} Gameplay & Release Info", game.name),
            format_title(f"{game.name} — Worth Checking Out?", game.name),
        ]
    if not hook:
        hook = _fallback_hook(game)
    if not summary:
        summary = f"Spotlight on {game.name}. Stay tuned for more upcoming and trending games!"

    return {
        "title": title_options[0],
        "title_options": title_options,
        "hook": hook,
        "description": assemble_description(summary, game, credit=credit),
        "tags": build_tags(game),
    }
