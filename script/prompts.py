"""
script/prompts.py
Prompt templates for Groq LLM generation of Shorts titles, hooks, and descriptions.
"""

from core.models import Game


def _game_context(game: Game, template_name: str) -> str:
    return (
        f"Game: {game.name}\n"
        f"Format: {template_name}\n"
        f"Release Date: {game.release_date or 'TBA'}\n"
        f"Platforms: {game.platforms or 'PC'}\n"
        f"Price: {game.price or 'Unknown'}\n"
        f"Publisher: {game.publisher or 'Unknown'}"
    )


def build_titles_prompt(game: Game, template_name: str, count: int = 3) -> str:
    return (
        f"Generate {count} catchy YouTube Shorts titles for this game.\n"
        "Rules:\n"
        f"- Each title MUST start with '{game.name}'.\n"
        "- Each title MUST be under 70 characters.\n"
        "- Return ONLY the titles, one per line, no numbering or quotes.\n\n"
        + _game_context(game, template_name)
    )


def build_hook_prompt(game: Game, template_name: str) -> str:
    return (
        "Write ONE high-retention spoken voiceover hook (max 22 words, 2 short punchy sentences) "
        "for a YouTube Short about this game.\n"
        "Rules:\n"
        "- Start with an immediate pattern-interrupt or curiosity hook (e.g. 'Stop scrolling—', 'You missed this...', 'This new game...').\n"
        "- Sound like an excited gaming creator talking to a friend, NOT a press release.\n"
        "- Mention the price if it is Free, or the release window if known.\n"
        "- Return ONLY the spoken text, no quotes, emojis, or stage directions.\n\n"
        + _game_context(game, template_name)
    )


def build_description_prompt(game: Game, template_name: str) -> str:
    return (
        "Write a concise 2-sentence YouTube Shorts description summarizing why players "
        "should check out this game. Do NOT include hashtags or credits (those are added separately). "
        "Return ONLY the description text.\n\n"
        + _game_context(game, template_name)
    )
