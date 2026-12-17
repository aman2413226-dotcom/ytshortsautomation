"""
script/metadata.py
Generates and formats YouTube Shorts titles (<70 chars, game name first),
voiceover hooks, descriptions with auto-credits & hashtags, and tags.
"""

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


def assemble_description(
    ai_summary: str,
    game: Game,
    credit: Optional[dict[str, str]] = None,
) -> str:
    """Combine AI summary with mandatory source credits and hashtags."""
    publisher = (credit or {}).get("publisher") or game.publisher or "Unknown Publisher"
    source_url = (credit or {}).get("source_url") or game.trailer_url or "N/A"
    license_note = (credit or {}).get("license_note") or "Official game trailer"

    game_tag = re.sub(r"[^a-zA-Z0-9]+", "", game.name)
    hashtags = f"#Shorts #Gaming #{game_tag}" if game_tag else "#Shorts #Gaming"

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
        rel = f"on {game.release_date}" if game.release_date else "soon"
        price = f"for {game.price}" if game.price else "on PC"
        hook = f"{game.name} is launching {rel} {price}. Here is your first look!"
    if not summary:
        summary = f"Spotlight on {game.name}. Stay tuned for more upcoming and trending games!"

    return {
        "title": title_options[0],
        "title_options": title_options,
        "hook": hook,
        "description": assemble_description(summary, game, credit=credit),
        "tags": build_tags(game),
    }
