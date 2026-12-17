"""
core/queue.py
Queue state, 30-video stock cap enforcement, and validated status transitions.
"""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from core.config import cfg
from core.db import db_session, init_db
from core.logger import get_logger
from core.models import (
    STOCK_STATUSES,
    TERMINAL_STATUSES,
    VALID_TRANSITIONS,
    Video,
    VideoStatus,
)

log = get_logger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class VideoQueue:
    """Manages the persistent SQLite video queue and stock cap."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        max_stock: Optional[int] = None,
    ):
        self.db_path = Path(db_path) if db_path is not None else cfg.db_path
        self.max_stock = max_stock if max_stock is not None else cfg.max_stock
        init_db(self.db_path)

    def stock_count(self) -> int:
        """Count videos currently in awaiting_review + approved."""
        placeholders = ",".join("?" for _ in STOCK_STATUSES)
        values = [s.value for s in STOCK_STATUSES]
        with db_session(self.db_path) as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM videos WHERE status IN ({placeholders})",
                values,
            ).fetchone()
            return int(row["cnt"])

    def can_produce(self) -> bool:
        """Return True if stock is below the configured cap."""
        return self.stock_count() < self.max_stock

    def enqueue_video(
        self,
        *,
        game_name: str,
        template: str,
        game_id: Optional[str] = None,
        status: VideoStatus | str = VideoStatus.DISCOVERED,
        title: Optional[str] = None,
        description: Optional[str] = None,
        tags: Optional[str] = None,
        file_path: Optional[str] = None,
        thumb_path: Optional[str] = None,
        source_url: Optional[str] = None,
        publisher: Optional[str] = None,
        license_note: Optional[str] = None,
        expires_at: Optional[str] = None,
        release_date: Optional[str] = None,
        genres: Optional[str] = None,
    ) -> int:
        """Insert a new video row and return its ID."""
        status_enum = VideoStatus(status)
        created_at = _utc_now_iso()
        with db_session(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO videos (
                    game_id, game_name, template, status, title, description,
                    tags, file_path, thumb_path, source_url, publisher,
                    license_note, created_at, expires_at, release_date, genres
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    game_id,
                    game_name,
                    template,
                    status_enum.value,
                    title,
                    description,
                    tags,
                    file_path,
                    thumb_path,
                    source_url,
                    publisher,
                    license_note,
                    created_at,
                    expires_at,
                    release_date,
                    genres,
                ),
            )
            video_id = int(cur.lastrowid)
        log.info(
            "Enqueued video #%d (%s) [%s]", video_id, game_name, status_enum.value
        )
        return video_id

    def get_video(self, video_id: int) -> Optional[Video]:
        """Fetch a single video by ID, or None if not found."""
        with db_session(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM videos WHERE id = ?", (video_id,)
            ).fetchone()
            return Video.from_row(row) if row else None

    def list_videos(
        self,
        status: Optional[VideoStatus | str] = None,
        limit: Optional[int] = None,
    ) -> list[Video]:
        """List videos, optionally filtered by status, ordered oldest first."""
        query = "SELECT * FROM videos"
        params: list = []
        if status is not None:
            query += " WHERE status = ?"
            params.append(VideoStatus(status).value)
        query += " ORDER BY created_at ASC, id ASC"
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)

        with db_session(self.db_path) as conn:
            rows = conn.execute(query, params).fetchall()
            return [Video.from_row(r) for r in rows]

    def counts_by_status(self) -> dict[str, int]:
        """Return a mapping of status -> row count for all present statuses."""
        with db_session(self.db_path) as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM videos GROUP BY status"
            ).fetchall()
            return {row["status"]: int(row["cnt"]) for row in rows}

    def transition_status(
        self,
        video_id: int,
        new_status: VideoStatus | str,
        *,
        error: Optional[str] = None,
        youtube_id: Optional[str] = None,
        publish_at: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Video:
        """
        Move a video to `new_status` if the transition is valid.
        Raises KeyError if video doesn't exist, ValueError if transition is invalid.
        """
        target = VideoStatus(new_status)
        video = self.get_video(video_id)
        if video is None:
            raise KeyError(f"Video #{video_id} not found")

        current = video.status
        if current == target:
            return video

        allowed = VALID_TRANSITIONS.get(current, frozenset())
        can_fail_or_expire = (
            current not in TERMINAL_STATUSES
            and target in (VideoStatus.FAILED, VideoStatus.EXPIRED)
        )
        if target not in allowed and not can_fail_or_expire:
            raise ValueError(
                f"Invalid status transition for video #{video_id}: "
                f"{current.value} -> {target.value}"
            )

        updates = ["status = ?"]
        params: list = [target.value]
        if error is not None:
            updates.append("error = ?")
            params.append(error)
        if youtube_id is not None:
            updates.append("youtube_id = ?")
            params.append(youtube_id)
        if publish_at is not None:
            updates.append("publish_at = ?")
            params.append(publish_at)
        if title is not None:
            updates.append("title = ?")
            params.append(title)

        params.append(video_id)
        with db_session(self.db_path) as conn:
            conn.execute(
                f"UPDATE videos SET {', '.join(updates)} WHERE id = ?",
                params,
            )

        log.info(
            "Video #%d transitioned: %s -> %s",
            video_id,
            current.value,
            target.value,
        )
        updated = self.get_video(video_id)
        assert updated is not None
        return updated

    def approve_video(self, video_id: int) -> Video:
        return self.transition_status(video_id, VideoStatus.APPROVED)

    def reject_video(self, video_id: int) -> Video:
        return self.transition_status(video_id, VideoStatus.REJECTED)

    def update_title(self, video_id: int, new_title: str) -> Video:
        """Update a video's title in SQLite without changing its status."""
        cleaned = new_title.strip()[:70]
        if not cleaned:
            raise ValueError("Title cannot be empty")
        video = self.get_video(video_id)
        if video is None:
            raise KeyError(f"Video #{video_id} not found")
        with db_session(self.db_path) as conn:
            conn.execute(
                "UPDATE videos SET title = ? WHERE id = ?",
                (cleaned, video_id),
            )
        log.info("Updated title for video #%d -> %s", video_id, cleaned)
        updated = self.get_video(video_id)
        assert updated is not None
        return updated

    def taken_publish_slots(self) -> set[str]:
        """Return all `publish_at` timestamps already claimed by scheduled/published videos."""
        with db_session(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT publish_at FROM videos
                WHERE publish_at IS NOT NULL
                  AND status IN (?, ?)
                """,
                (VideoStatus.SCHEDULED.value, VideoStatus.PUBLISHED.value),
            ).fetchall()
            return {row["publish_at"] for row in rows if row["publish_at"]}

    def list_approved_prioritized(self, today: Optional[date] = None) -> list[Video]:
        """
        Return all approved videos sorted by publish priority:
        1. Unreleased games (release_date > today), nearest release first.
        2. Games released in the last 7 days (today - 7d <= release_date <= today), newest first.
        3. Everything else, oldest created_at first.
        """
        videos = self.list_videos(status=VideoStatus.APPROVED)
        if not videos:
            return []

        ref = today or datetime.now(timezone.utc).date()
        week_ago = ref - timedelta(days=7)

        def _priority_key(v: Video):
            rel: Optional[date] = None
            if v.release_date:
                try:
                    rel = date.fromisoformat(v.release_date[:10])
                except ValueError:
                    rel = None

            if rel is not None and rel > ref:
                return (0, rel.toordinal(), v.created_at or "", v.id)
            if rel is not None and week_ago <= rel <= ref:
                return (1, -rel.toordinal(), v.created_at or "", v.id)
            return (2, 0, v.created_at or "", v.id)

        videos.sort(key=_priority_key)
        return videos

    def next_approved_video(self, today: Optional[date] = None) -> Optional[Video]:
        """Return the highest-priority approved video."""
        ranked = self.list_approved_prioritized(today=today)
        return ranked[0] if ranked else None

    def mark_featured(self, game_id: str) -> None:
        """Record that a game was featured now (used for novelty scoring)."""
        with db_session(self.db_path) as conn:
            conn.execute(
                "INSERT INTO featured_log (game_id, featured_at) VALUES (?, ?)",
                (game_id, _utc_now_iso()),
            )

    def queued_game_ids(self, max_failures: int = 3) -> set[str]:
        """
        Return game_ids that should be skipped:
        - Any game currently queued/active/scheduled/published (not failed/expired), OR
        - Any game that has already failed `max_failures` (default 3) or more times.
        """
        with db_session(self.db_path) as conn:
            active_rows = conn.execute(
                """
                SELECT DISTINCT game_id FROM videos
                WHERE game_id IS NOT NULL
                  AND status NOT IN (?, ?)
                """,
                (VideoStatus.FAILED.value, VideoStatus.EXPIRED.value),
            ).fetchall()
            skip = {row["game_id"] for row in active_rows if row["game_id"]}

            failed_rows = conn.execute(
                """
                SELECT game_id, COUNT(*) AS cnt FROM videos
                WHERE game_id IS NOT NULL AND status = ?
                GROUP BY game_id
                HAVING cnt >= ?
                """,
                (VideoStatus.FAILED.value, max_failures),
            ).fetchall()
            skip.update(row["game_id"] for row in failed_rows if row["game_id"])
            return skip

    def was_recently_featured(self, game_id: str, days: Optional[int] = None) -> bool:
        """Return True if game_id was featured within the last `days` days."""
        window = days if days is not None else cfg.novelty_window_days
        cutoff = (datetime.now(timezone.utc) - timedelta(days=window)).isoformat()
        with db_session(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT 1 FROM featured_log
                WHERE game_id = ? AND featured_at >= ?
                LIMIT 1
                """,
                (game_id, cutoff),
            ).fetchone()
            return row is not None
