"""
fetch/sources.py
Domain whitelist and license/credit metadata helpers for downloaded trailers.
"""

import json
from pathlib import Path
from urllib.parse import urlparse

from core.models import Game

# Approved domains mapped to their default source label / license note.
ALLOWED_DOMAINS: dict[str, str] = {
    "steamstatic.com": "Official Steam Store trailer",
    "steampowered.com": "Official Steam Store trailer",
    "akamaihd.net": "Official Steam CDN trailer",
    "youtube.com": "Official game trailer (YouTube)",
    "youtu.be": "Official game trailer (YouTube)",
    "wikimedia.org": "Wikimedia Commons (check per-file license)",
    "pexels.com": "Pexels Free License",
    "pixabay.com": "Pixabay Content License",
    "mixkit.co": "Mixkit Free License",
}


def _match_domain(hostname: str) -> str | None:
    host = hostname.lower().strip(".")
    for domain in ALLOWED_DOMAINS:
        if host == domain or host.endswith(f".{domain}"):
            return domain
    return None


def is_allowed_source(url: str) -> bool:
    """Return True if URL uses http(s) and belongs to an approved domain."""
    if not url:
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    return _match_domain(parsed.hostname) is not None


def build_credit_record(game: Game, source_url: str) -> dict[str, str]:
    """Build standardized credit & license metadata for a downloaded asset."""
    parsed = urlparse(source_url.strip())
    domain = _match_domain(parsed.hostname or "")
    base_note = ALLOWED_DOMAINS.get(domain or "", "Approved source")
    publisher = game.publisher or "Unknown Publisher"
    return {
        "game_id": game.game_id,
        "game_name": game.name,
        "publisher": publisher,
        "source_url": source_url,
        "license_note": f"{base_note} | Publisher: {publisher}",
    }


def save_source_sidecar(media_path: Path, credit: dict[str, str]) -> Path:
    """Save license/credit metadata alongside a downloaded media file."""
    sidecar = media_path.with_suffix(media_path.suffix + ".credit.json")
    with open(sidecar, "w", encoding="utf-8") as f:
        json.dump(credit, f, indent=2, ensure_ascii=False)
    return sidecar
