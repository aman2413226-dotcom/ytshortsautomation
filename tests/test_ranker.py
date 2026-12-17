"""
tests/test_ranker.py
Tests for Step 2: discovery ranking, novelty penalty, deduplication, and DB persistence.
"""

from datetime import date, timedelta

from core.db import db_session
from core.models import Game
from core.queue import VideoQueue
from discover.ranker import (
    merge_and_dedupe,
    rank_games,
    release_proximity_score,
    save_games_to_db,
)


def test_release_proximity_score():
    today = date(2026, 12, 17)
    assert release_proximity_score("2026-12-17", today=today) == 1.0
    assert release_proximity_score("2026-12-19", today=today) == 1.0
    mid = release_proximity_score((today + timedelta(days=30)).isoformat(), today=today)
    assert 0.45 <= mid <= 0.55
    assert release_proximity_score((today + timedelta(days=90)).isoformat(), today=today) == 0.0


def test_recently_featured_game_drops_down_list(tmp_path):
    q = VideoQueue(db_path=tmp_path / "rank.sqlite", max_stock=30)
    today = date(2026, 12, 17)

    games = [
        Game(game_id="steam:1", name="Top Hype", popularity=0.95, release_date=today.isoformat(), source="steam"),
        Game(game_id="steam:2", name="Runner Up", popularity=0.80, release_date=today.isoformat(), source="steam"),
        Game(game_id="steam:3", name="Third Place", popularity=0.60, release_date=today.isoformat(), source="steam"),
    ]

    before = rank_games(games, q, today=today)
    assert [g.game_id for g in before] == ["steam:1", "steam:2", "steam:3"]

    # Feature Top Hype now -> it must drop below Runner Up and Third Place
    q.mark_featured("steam:1")
    after = rank_games(games, q, today=today)
    assert after[0].game_id == "steam:2"
    assert after[-1].game_id == "steam:1"

    # With skip_recent=True, steam:1 is omitted completely
    filtered = rank_games(games, q, skip_recent=True, today=today)
    assert "steam:1" not in [g.game_id for g in filtered]


def test_merge_and_dedupe_combines_sources():
    g_igdb = Game(
        game_id="igdb:100",
        name="Hades II",
        popularity=0.7,
        release_date="2026-12-20",
        source="igdb",
    )
    g_steam = Game(
        game_id="steam:1145350",
        name="Hades II",
        popularity=0.9,
        source="steam",
        trailer_url="https://cdn.akamai.steamstatic.com/trailer.mp4",
        publisher="Supergiant Games",
        price="$29.99",
    )

    merged = merge_and_dedupe([g_igdb, g_steam])
    assert len(merged) == 1
    m = merged[0]
    assert m.popularity == 0.9
    assert m.release_date == "2026-12-20"
    assert m.trailer_url == "https://cdn.akamai.steamstatic.com/trailer.mp4"
    assert m.publisher == "Supergiant Games"
    assert m.price == "$29.99"


def test_save_games_to_db(tmp_path):
    db_file = tmp_path / "games.sqlite"
    q = VideoQueue(db_path=db_file, max_stock=30)
    games = [
        Game(game_id="steam:42", name="Test Game", popularity=0.85, score=0.88, source="steam", publisher="Pub"),
    ]
    save_games_to_db(games, db_path=q.db_path)

    with db_session(q.db_path) as conn:
        row = conn.execute("SELECT * FROM games WHERE game_id = 'steam:42'").fetchone()
        assert row is not None
        assert row["name"] == "Test Game"
        assert row["score"] == 0.88
        assert row["publisher"] == "Pub"


def test_min_popularity_and_priority_publisher_bonus(tmp_path, monkeypatch):
    from core.config import cfg
    from discover.ranker import score_breakdown

    monkeypatch.setattr(cfg, "min_popularity", 0.4)
    monkeypatch.setattr(cfg, "priority_publishers", ["Valve", "Capcom"])
    monkeypatch.setattr(cfg, "publisher_bonus", 0.12)

    q = VideoQueue(db_path=tmp_path / "pop.sqlite", max_stock=30)
    today = date(2026, 12, 18)

    obscure = Game(game_id="steam:1", name="Obscure Indie", popularity=0.30, release_date=today.isoformat())
    normal = Game(game_id="steam:2", name="Known Indie", popularity=0.70, release_date=today.isoformat(), publisher="Other Studio")
    priority = Game(game_id="steam:3", name="Capcom Hit", popularity=0.70, release_date=today.isoformat(), publisher="Capcom")

    ranked = rank_games([obscure, normal, priority], q, today=today)
    assert [g.game_id for g in ranked] == ["steam:3", "steam:2"]
    assert ranked[0].score > ranked[1].score
    _, reason = score_breakdown(priority, today=today)
    assert "pub=+0.12" in reason


def test_steam_coming_soon_and_new_releases_low_popularity(monkeypatch):
    from discover import steam as steam_mod

    fake_cats = {
        "top_sellers": {"items": [{"id": 100, "name": "Top Seller", "final_price": 2999}]},
        "new_releases": {"items": [{"id": 200, "name": "New Release", "final_price": 499}]},
        "coming_soon": {"items": [{"id": 300, "name": "Coming Soon", "final_price": 0}]},
    }
    monkeypatch.setattr(steam_mod, "_fetch_featured_categories", lambda use_cache=True: fake_cats)

    games = steam_mod.fetch_steam_games(enrich_details=False, use_cache=True)
    by_id = {g.game_id: g for g in games}
    assert by_id["steam:100"].popularity >= 0.4
    assert by_id["steam:200"].popularity < 0.4
    assert by_id["steam:300"].popularity < 0.4


def test_rank_command_prints_reasons_without_creating_videos(tmp_path, monkeypatch, capsys):
    from core.config import cfg
    from discover import ranker as ranker_mod
    import main as main_mod

    db_file = tmp_path / "rank_cli.sqlite"
    monkeypatch.setattr(cfg, "db_path", db_file)
    monkeypatch.setattr(cfg, "data_dir", tmp_path)

    sample = [
        Game(game_id="igdb:1", name="Big Title", popularity=0.9, release_date="2026-12-20", publisher="Valve", score=0.95),
    ]
    monkeypatch.setattr(ranker_mod, "discover_and_rank", lambda q, use_cache=True: sample)

    rc = main_mod.main(["rank", "--top", "20"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Big Title" in out
    assert "pop=0.90" in out
    assert VideoQueue(db_path=db_file).list_videos() == []
