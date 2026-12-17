"""
script/prompts.py
Prompt templates for Groq LLM generation of Shorts titles, 60-70 word scripts,
and descriptions strictly grounded in supplied game facts.
"""

from core.models import Game


def _game_context(game: Game, template_name: str, *, include_trailer: bool = True) -> str:
    lines = [
        f"Game: {game.name}",
        f"Format: {template_name}",
        f"Release Date: {game.release_date or 'Unknown'}",
        f"Platforms: {game.platforms or 'PC'}",
    ]
    if game.price:
        lines.append(f"Price: {game.price}")
    if game.publisher:
        lines.append(f"Publisher: {game.publisher}")
    if game.genres:
        lines.append(f"Genres: {game.genres}")
    if game.themes:
        lines.append(f"Themes: {game.themes}")
    if include_trailer and game.trailer_name:
        lines.append(f"Trailer: {game.trailer_name}")
    if game.summary:
        lines.append(f"Summary: {game.summary[:600]}")
    return "\n".join(lines)


def build_titles_prompt(game: Game, template_name: str, count: int = 3) -> str:
    return (
        f"Generate {count} catchy YouTube Shorts titles for this game.\n"
        "Rules:\n"
        f"- Each title MUST start with '{game.name}'.\n"
        "- Each title MUST be under 70 characters.\n"
        "- Use ONLY the supplied facts.\n"
        "- Return ONLY the titles, one per line, no numbering or quotes.\n\n"
        + _game_context(game, template_name)
    )


def build_hook_prompt(game: Game, template_name: str) -> str:
    return (
        "Write a natural spoken YouTube Shorts voiceover script of 45 to 60 words.\n"
        "Style & Rules:\n"
        "- Casual spoken English with natural contractions (it's, you're, don't, that's).\n"
        "- Short, punchy sentences.\n"
        "- NO ad or clickbait phrases (never say 'Stop scrolling', 'Don't miss out', "
        "'Get ready', 'Watch now', 'Check it out', or 'Available now').\n"
        "- Do NOT read out platforms or release dates (they are already shown on screen).\n"
        "- Use ONLY the supplied facts below. NEVER invent features, modes, or lore.\n"
        "- A trailer title is NOT a game feature — never treat it as gameplay.\n"
        "- Return ONLY the spoken sentences with no emojis, quotes, or stage directions.\n\n"
        + _game_context(game, template_name, include_trailer=False)
    )


def build_description_prompt(game: Game, template_name: str) -> str:
    return (
        "Write a concise 2-sentence YouTube Shorts description using ONLY the supplied facts. "
        "Do NOT include hashtags or credits (those are added separately). "
        "Return ONLY the description text.\n\n"
        + _game_context(game, template_name)
    )
