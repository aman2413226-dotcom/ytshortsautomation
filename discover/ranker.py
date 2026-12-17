"""
discover/ranker.py
Scores, deduplicates, ranks, and persists discovered games.
"""

from datetime import date, datetime, timezone
from pathlib import Path
import re
from typing import Optional

from core.config import cfg
from core.db import db_session
from core.logger import get_logger
from core.models import Game
from core.queue import VideoQueue
from discover.igdb import fetch_igdb_games
from discover.steam import fetch_steam_games

log = get_logger(__name__)


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def release_proximity_score(
    release_date: Optional[str],
    today: Optional[date] = None,
) -> float:
    """
    Score 0.0..1.0 based on how close the release date is to today.
    Games releasing within 60 days score higher; today/this week is near 1.0.
    """
    if not release_date:
        return 0.2
    try:
        rel = date.fromisoformat(release_date[:10])
    except ValueError:
        return 0.2

    ref = today or datetime.now(timezone.utc).date()
    days_diff = abs((rel - ref).days)
    if days_diff <= 3:
        return 1.0
    return round(max(0.0, 1.0 - (days_diff / 60.0)), 4)


def is_priority_publisher(publisher: Optional[str]) -> bool:
    """Return True if `publisher` matches any entry in cfg.priority_publishers."""
    if not publisher:
        return False
    pub_low = publisher.lower()
    return any(p.lower() in pub_low for p in cfg.priority_publishers if p.strip())


def score_breakdown(
    game: Game,
    *,
    recently_featured: bool = False,
    today: Optional[date] = None,
) -> tuple[float, str]:
    """
    Compute `(score, reason_string)` from popularity, release proximity,
    novelty, and optional priority_publishers bonus.
    """
    pop = max(0.0, min(1.0, float(game.popularity)))
    prox = release_proximity_score(game.release_date, today=today)
    novelty = 0.0 if recently_featured else 1.0
    pub_bonus = cfg.publisher_bonus if is_priority_publisher(game.publisher) else 0.0

    base = (0.50 * pop) + (0.30 * prox) + (0.20 * novelty) + pub_bonus
    if recently_featured:
        base *= 0.15
    score = round(base, 4)

    parts = [f"pop={pop:.2f}", f"prox={prox:.2f}", f"nov={novelty:.1f}"]
    if pub_bonus > 0:
        parts.append(f"pub=+{pub_bonus:.2f} ({game.publisher})")
    if recently_featured:
        parts.append("recent=x0.15")
    return score, " ".join(parts)


def score_game(
    game: Game,
    *,
    recently_featured: bool = False,
    today: Optional[date] = None,
) -> float:
    """
    Compute final ranking score = popularity + release proximity + novelty + publisher bonus.
    """
    score, _ = score_breakdown(game, recently_featured=recently_featured, today=today)
    return score


def merge_and_dedupe(games: list[Game]) -> list[Game]:
    """Deduplicate games across sources by normalized name, keeping richer metadata."""
    by_name: dict[str, Game] = {}
    for g in games:
        key = _normalize_name(g.name)
        if not key:
            continue
        existing = by_name.get(key)
        if existing is None:
            by_name[key] = g
            continue

        # Merge missing fields from the other source and keep higher popularity
        existing.popularity = max(existing.popularity, g.popularity)
        if not existing.release_date and g.release_date:
            existing.release_date = g.release_date
        if not existing.trailer_url and g.trailer_url:
            existing.trailer_url = g.trailer_url
            existing.trailer_name = g.trailer_name
        if not existing.publisher and g.publisher:
            existing.publisher = g.publisher
        if not existing.price and g.price:
            existing.price = g.price
        if not existing.platforms and g.platforms:
            existing.platforms = g.platforms
        if not existing.summary and g.summary:
            existing.summary = g.summary
        if not existing.genres and g.genres:
            existing.genres = g.genres
        if not existing.themes and g.themes:
            existing.themes = g.themes

    return list(by_name.values())


def save_games_to_db(games: list[Game], db_path: Optional[Path] = None) -> None:
    """Upsert ranked games into the SQLite `games` table."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with db_session(db_path) as conn:
        for g in games:
            conn.execute(
                """
                INSERT INTO games (
                    game_id, name, source, release_date, popularity, score,
                    trailer_url, trailer_name, publisher, price, platforms,
                    summary, genres, themes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    name         = excluded.name,
                    source       = excluded.source,
                    release_date = COALESCE(excluded.release_date, games.release_date),
                    popularity   = excluded.popularity,
                    score        = excluded.score,
                    trailer_url  = COALESCE(excluded.trailer_url, games.trailer_url),
                    trailer_name = COALESCE(excluded.trailer_name, games.trailer_name),
                    publisher    = COALESCE(excluded.publisher, games.publisher),
                    price        = COALESCE(excluded.price, games.price),
                    platforms    = COALESCE(excluded.platforms, games.platforms),
                    summary      = COALESCE(excluded.summary, games.summary),
                    genres       = COALESCE(excluded.genres, games.genres),
                    themes       = COALESCE(excluded.themes, games.themes),
                    updated_at   = excluded.updated_at
                """,
                (
                    g.game_id,
                    g.name,
                    g.source,
                    g.release_date,
                    g.popularity,
                    g.score,
                    g.trailer_url,
                    g.trailer_name,
                    g.publisher,
                    g.price,
                    g.platforms,
                    g.summary,
                    g.genres,
                    g.themes,
                    now_iso,
                ),
            )


def rank_games(
    games: list[Game],
    queue: VideoQueue,
    *,
    skip_recent: bool = False,
    today: Optional[date] = None,
) -> list[Game]:
    """Deduplicate, score against featured_log novelty window, and sort descending."""
    merged = merge_and_dedupe(games)
    ranked: list[Game] = []

    for game in merged:
        if float(game.popularity) < cfg.min_popularity:
            continue
        recent = queue.was_recently_featured(
            game.game_id, days=cfg.novelty_window_days
        )
        if skip_recent and recent:
            continue
        game.score = score_game(game, recently_featured=recent, today=today)
        if game.score >= cfg.min_score_threshold or recent:
            ranked.append(game)

    ranked.sort(key=lambda g: g.score, reverse=True)
    return ranked


def discover_and_rank(
    queue: Optional[VideoQueue] = None,
    *,
    use_cache: bool = True,
    skip_recent: bool = False,
) -> list[Game]:
    """
    Fetch games from IGDB + Steam, rank them, persist to SQLite, and return them.
    """
    q = queue or VideoQueue()
    raw_games: list[Game] = []

    try:
        raw_games.extend(fetch_igdb_games(use_cache=use_cache))
    except Exception as exc:
        log.warning("IGDB discovery failed: %s", exc)

    try:
        raw_games.extend(fetch_steam_games(use_cache=use_cache))
    except Exception as exc:
        log.warning("Steam discovery failed: %s", exc)

    ranked = rank_games(raw_games, q, skip_recent=skip_recent)
    if ranked:
        save_games_to_db(ranked, db_path=q.db_path)
    log.info("Ranked %d discovered games.", len(ranked))
    return ranked
