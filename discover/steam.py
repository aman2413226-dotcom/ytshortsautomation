"""
discover/steam.py
Fetches upcoming and top-selling games from the public Steam Store API.
No API key required; responses are cached to respect Steam's rate limits.
"""

from datetime import datetime
import time
from typing import Optional
import requests

from core.logger import get_logger
from core.models import Game
from discover import read_cache, write_cache

log = get_logger(__name__)

FEATURED_CATEGORIES_URL = "https://store.steampowered.com/api/featuredcategories"
APP_DETAILS_URL = "https://store.steampowered.com/api/appdetails"

_HEADERS = {"User-Agent": "ShortsBot/1.0"}


def _fetch_featured_categories(use_cache: bool = True) -> dict:
    if use_cache:
        cached = read_cache("steam_featured_categories", ttl_hours=6.0)
        if isinstance(cached, dict):
            return cached

    resp = requests.get(
        FEATURED_CATEGORIES_URL,
        params={"cc": "us", "l": "en"},
        headers=_HEADERS,
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict):
        write_cache("steam_featured_categories", data)
    return data


def _fetch_app_details(appid: int, use_cache: bool = True) -> Optional[dict]:
    cache_key = f"steam_app_{appid}"
    if use_cache:
        cached = read_cache(cache_key, ttl_hours=24.0)
        if isinstance(cached, dict):
            return cached

    try:
        resp = requests.get(
            APP_DETAILS_URL,
            params={"appids": str(appid), "cc": "us", "l": "en"},
            headers=_HEADERS,
            timeout=15,
        )
        resp.raise_for_status()
        payload = resp.json().get(str(appid), {})
        if payload.get("success") and isinstance(payload.get("data"), dict):
            write_cache(cache_key, payload["data"])
            return payload["data"]
    except requests.RequestException as exc:
        log.debug("Steam appdetails failed for %s: %s", appid, exc)
    return None


def _parse_steam_date(date_str: str) -> Optional[str]:
    """Best-effort parse of Steam date strings like 'Nov 14, 2026' or '14 Nov, 2026'."""
    if not date_str:
        return None
    cleaned = date_str.strip()
    for fmt in ("%b %d, %Y", "%d %b, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def fetch_steam_games(
    limit: int = 20,
    enrich_details: bool = True,
    use_cache: bool = True,
) -> list[Game]:
    """
    Fetch top-selling, new-release, and coming-soon games from Steam.
    """
    data = _fetch_featured_categories(use_cache=use_cache)
    categories = [
        ("top_sellers", 1.0),
        ("new_releases", 0.30),
        ("coming_soon", 0.25),
    ]

    seen: dict[int, Game] = {}
    for cat_key, cat_weight in categories:
        items = (data.get(cat_key) or {}).get("items") or []
        for rank_idx, item in enumerate(items):
            appid = item.get("id")
            name = item.get("name")
            if not appid or not name:
                continue

            # Position-based popularity within the category (0.2 .. 1.0)
            pos_score = max(0.2, 1.0 - (rank_idx * 0.05))
            pop = round(min(1.0, pos_score * cat_weight), 4)

            if appid in seen:
                seen[appid].popularity = max(seen[appid].popularity, pop)
                continue

            final_price = item.get("final_price")
            price_str = (
                "Free"
                if final_price == 0
                else (f"${final_price / 100:.2f}" if isinstance(final_price, int) else None)
            )
            seen[appid] = Game(
                game_id=f"steam:{appid}",
                name=name,
                popularity=pop,
                source="steam",
                price=price_str,
                platforms="PC",
            )

    games = list(seen.values())[:limit]

    if enrich_details:
        for game in games:
            appid = int(game.game_id.split(":", 1)[1])
            details = _fetch_app_details(appid, use_cache=use_cache)
            if not details:
                continue
            if not game.summary and details.get("short_description"):
                game.summary = str(details["short_description"]).strip()
            steam_genres = [
                g.get("description") for g in (details.get("genres") or [])
                if isinstance(g, dict) and g.get("description")
            ]
            if steam_genres and not game.genres:
                game.genres = ", ".join(steam_genres)
            publishers = details.get("publishers") or []
            if publishers:
                game.publisher = publishers[0]
            rel = (details.get("release_date") or {}).get("date", "")
            parsed_date = _parse_steam_date(rel)
            if parsed_date:
                game.release_date = parsed_date
            movies = details.get("movies") or []
            for m in reversed(movies):
                mp4 = (m.get("mp4") or {}).get("max") or (m.get("mp4") or {}).get("480")
                webm = (m.get("webm") or {}).get("max") or (m.get("webm") or {}).get("480")
                hls = m.get("hls_h264")
                if mp4 or webm or hls:
                    game.trailer_url = mp4 or webm or hls
                    game.trailer_name = m.get("name")
                    break
            # Gentle pacing if we just hit Steam's live appdetails endpoint
            if not use_cache:
                time.sleep(0.25)

    log.info("Fetched %d games from Steam.", len(games))
    return games
