"""
core/db.py
SQLite connection management and schema initialization.
"""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator, Optional

from core.config import cfg
from core.logger import get_logger

log = get_logger(__name__)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS videos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id       TEXT,
    game_name     TEXT NOT NULL,
    template      TEXT NOT NULL,
    status        TEXT NOT NULL,
    title         TEXT,
    description   TEXT,
    tags          TEXT,
    file_path     TEXT,
    thumb_path    TEXT,
    source_url    TEXT,
    publisher     TEXT,
    license_note  TEXT,
    created_at    TEXT NOT NULL,
    expires_at    TEXT,
    publish_at    TEXT,
    youtube_id    TEXT,
    error         TEXT,
    release_date  TEXT,
    genres        TEXT
);

CREATE TABLE IF NOT EXISTS featured_log (
    game_id     TEXT NOT NULL,
    featured_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS games (
    game_id      TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    source       TEXT NOT NULL,
    release_date TEXT,
    popularity   REAL DEFAULT 0.0,
    score        REAL DEFAULT 0.0,
    trailer_url  TEXT,
    trailer_name TEXT,
    publisher    TEXT,
    price        TEXT,
    platforms    TEXT,
    summary      TEXT,
    genres       TEXT,
    themes       TEXT,
    updated_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_videos_status
    ON videos(status);

CREATE INDEX IF NOT EXISTS idx_videos_created_at
    ON videos(created_at);

CREATE INDEX IF NOT EXISTS idx_featured_log_game
    ON featured_log(game_id, featured_at);

CREATE INDEX IF NOT EXISTS idx_games_score
    ON games(score DESC);
"""


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Open a SQLite connection with Row factory and WAL mode enabled."""
    path = Path(db_path) if db_path is not None else cfg.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """Context manager that commits on success, rolls back on error, and closes."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Path] = None) -> Path:
    """Create tables and indexes if they do not exist, migrating new columns safely."""
    path = Path(db_path) if db_path is not None else cfg.db_path
    with db_session(path) as conn:
        conn.executescript(SCHEMA_SQL)
        existing_game_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(games)").fetchall()
        }
        for col_name in ("trailer_name", "summary", "genres", "themes"):
            if col_name not in existing_game_cols:
                conn.execute(f"ALTER TABLE games ADD COLUMN {col_name} TEXT")

        existing_video_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(videos)").fetchall()
        }
        for col_name in ("release_date", "genres"):
            if col_name not in existing_video_cols:
                conn.execute(f"ALTER TABLE videos ADD COLUMN {col_name} TEXT")
    log.debug("Database initialized at %s", path)
    return path
