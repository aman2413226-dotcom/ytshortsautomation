"""
discover/igdb.py
Fetches upcoming and popular games from the IGDB v4 API (via Twitch OAuth).
"""

from datetime import datetime, timedelta, timezone
import time
from typing import Optional
import requests

from core.config import cfg
from core.logger import get_logger
from core.models import Game
from discover import read_cache, write_cache

log = get_logger(__name__)

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
IGDB_GAMES_URL = "https://api.igdb.com/v4/games"


def _has_valid_credentials() -> bool:
    cid = cfg.igdb_client_id.strip()
    secret = cfg.igdb_client_secret.strip()
    if not cid or not secret:
        return False
    if "your_" in cid or "your_" in secret:
        return False
    return True


def _get_access_token() -> Optional[str]:
    cached = read_cache("igdb_token", ttl_hours=12.0)
    if isinstance(cached, dict) and cached.get("access_token"):
        return cached["access_token"]

    resp = requests.post(
        TWITCH_TOKEN_URL,
        data={
            "client_id": cfg.igdb_client_id,
            "client_secret": cfg.igdb_client_secret,
            "grant_type": "client_credentials",
        },
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    token = data.get("access_token")
    if token:
        write_cache("igdb_token", {"access_token": token, "fetched_at": time.time()})
    return token


def _parse_igdb_game(row: dict) -> Game:
    ts = row.get("first_release_date")
    release_date = (
        datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
        if ts
        else None
    )

    # Combine hypes, follows, and rating count into a raw popularity metric
    hypes = float(row.get("hypes") or 0)
    follows = float(row.get("follows") or 0)
    ratings = float(row.get("total_rating_count") or 0)
    raw_pop = hypes * 1.5 + follows + ratings
    # Smoothly normalize IGDB interest (0.0 - 1.0); 0 interest stays 0.0
    popularity = min(1.0, raw_pop / 100.0) if raw_pop > 0 else 0.0

    platforms_list = [
        p.get("abbreviation") or p.get("name", "")
        for p in (row.get("platforms") or [])
        if isinstance(p, dict)
    ]
    platforms = ", ".join(p for p in platforms_list if p)[:120] or None

    publisher = None
    for ic in row.get("involved_companies") or []:
        if isinstance(ic, dict) and ic.get("publisher"):
            comp = ic.get("company") or {}
            if comp.get("name"):
                publisher = comp["name"]
                break

    trailer_url = None
    trailer_name = None
    videos = [v for v in (row.get("videos") or []) if isinstance(v, dict) and v.get("video_id")]
    if videos:
        # Prefer launch/release/gameplay trailers; otherwise take the newest (last) entry
        preferred = [
            v for v in videos
            if any(k in (v.get("name") or "").lower() for k in ("launch", "release", "gameplay", "trailer"))
        ]
        chosen = preferred[-1] if preferred else videos[-1]
        trailer_url = f"https://www.youtube.com/watch?v={chosen['video_id']}"
        trailer_name = chosen.get("name")

    genres = ", ".join(
        g["name"] for g in (row.get("genres") or []) if isinstance(g, dict) and g.get("name")
    ) or None
    themes = ", ".join(
        t["name"] for t in (row.get("themes") or []) if isinstance(t, dict) and t.get("name")
    ) or None
    summary = (row.get("summary") or "").strip() or None

    return Game(
        game_id=f"igdb:{row['id']}",
        name=row["name"],
        release_date=release_date,
        popularity=round(popularity, 4),
        source="igdb",
        trailer_url=trailer_url,
        trailer_name=trailer_name,
        publisher=publisher,
        platforms=platforms,
        summary=summary,
        genres=genres,
        themes=themes,
    )


def fetch_igdb_games(limit: int = 25, use_cache: bool = True) -> list[Game]:
    """
    Fetch upcoming (next 60 days) and recently released (last 14 days) games
    from IGDB. Returns [] if IGDB credentials are not configured.
    """
    if not _has_valid_credentials():
        log.warning("IGDB credentials not configured — skipping IGDB discovery.")
        return []

    cache_key = f"igdb_games_{limit}"
    if use_cache:
        cached = read_cache(cache_key, ttl_hours=6.0)
        if isinstance(cached, list):
            log.info("Loaded %d IGDB games from cache.", len(cached))
            return [_parse_igdb_game(row) for row in cached]

    token = _get_access_token()
    if not token:
        log.warning("Could not obtain IGDB OAuth token.")
        return []

    now = datetime.now(timezone.utc)
    start_ts = int((now - timedelta(days=14)).timestamp())
    end_ts = int((now + timedelta(days=90)).timestamp())

    query = (
        "fields name,summary,first_release_date,hypes,follows,total_rating_count,"
        "genres.name,themes.name,"
        "platforms.abbreviation,involved_companies.publisher,"
        "involved_companies.company.name,videos.video_id,videos.name; "
        f"where first_release_date >= {start_ts} & first_release_date <= {end_ts} "
        "& game_type = 0; "
        "sort hypes desc; "
        f"limit {limit};"
    )

    resp = requests.post(
        IGDB_GAMES_URL,
        headers={
            "Client-ID": cfg.igdb_client_id,
            "Authorization": f"Bearer {token}",
        },
        data=query,
        timeout=20,
    )
    resp.raise_for_status()
    rows = resp.json()

    if isinstance(rows, list):
        write_cache(cache_key, rows)
        games = [_parse_igdb_game(r) for r in rows if r.get("name")]
        log.info("Fetched %d games from IGDB.", len(games))
        return games

    return []
