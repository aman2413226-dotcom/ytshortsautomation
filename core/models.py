"""
core/models.py
Domain models and status definitions for Shorts Bot.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional
import sqlite3


class VideoStatus(str, Enum):
    DISCOVERED = "discovered"
    FETCHED = "fetched"
    CLIPPED = "clipped"
    EDITED = "edited"
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    UPLOADING = "uploading"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    REJECTED = "rejected"
    FAILED = "failed"
    EXPIRED = "expired"


# Videos in these statuses count toward the 30-video queue cap.
STOCK_STATUSES: tuple[VideoStatus, ...] = (
    VideoStatus.AWAITING_REVIEW,
    VideoStatus.APPROVED,
)

# Allowed forward transitions (FAILED and EXPIRED are allowed from any non-terminal state).
TERMINAL_STATUSES: frozenset[VideoStatus] = frozenset(
    {
        VideoStatus.PUBLISHED,
        VideoStatus.REJECTED,
        VideoStatus.FAILED,
        VideoStatus.EXPIRED,
    }
)

VALID_TRANSITIONS: dict[VideoStatus, frozenset[VideoStatus]] = {
    VideoStatus.DISCOVERED: frozenset({VideoStatus.FETCHED}),
    VideoStatus.FETCHED: frozenset({VideoStatus.CLIPPED}),
    VideoStatus.CLIPPED: frozenset({VideoStatus.EDITED}),
    VideoStatus.EDITED: frozenset({VideoStatus.AWAITING_REVIEW}),
    VideoStatus.AWAITING_REVIEW: frozenset({VideoStatus.APPROVED, VideoStatus.REJECTED}),
    VideoStatus.APPROVED: frozenset({VideoStatus.UPLOADING, VideoStatus.SCHEDULED, VideoStatus.REJECTED}),
    VideoStatus.UPLOADING: frozenset({VideoStatus.SCHEDULED}),
    VideoStatus.SCHEDULED: frozenset({VideoStatus.PUBLISHED}),
    VideoStatus.PUBLISHED: frozenset(),
    VideoStatus.REJECTED: frozenset(),
    VideoStatus.FAILED: frozenset(),
    VideoStatus.EXPIRED: frozenset(),
}


@dataclass
class Game:
    game_id: str
    name: str
    release_date: Optional[str] = None
    popularity: float = 0.0
    source: str = "igdb"
    trailer_url: Optional[str] = None
    trailer_name: Optional[str] = None
    publisher: Optional[str] = None
    price: Optional[str] = None
    platforms: Optional[str] = None
    summary: Optional[str] = None
    genres: Optional[str] = None
    themes: Optional[str] = None
    score: float = 0.0


@dataclass
class Video:
    id: int
    game_id: Optional[str]
    game_name: str
    template: str
    status: VideoStatus
    title: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[str] = None
    file_path: Optional[str] = None
    thumb_path: Optional[str] = None
    source_url: Optional[str] = None
    publisher: Optional[str] = None
    license_note: Optional[str] = None
    created_at: Optional[str] = None
    expires_at: Optional[str] = None
    publish_at: Optional[str] = None
    youtube_id: Optional[str] = None
    error: Optional[str] = None
    release_date: Optional[str] = None
    genres: Optional[str] = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Video":
        keys = row.keys()
        return cls(
            id=row["id"],
            game_id=row["game_id"],
            game_name=row["game_name"],
            template=row["template"],
            status=VideoStatus(row["status"]),
            title=row["title"],
            description=row["description"],
            tags=row["tags"],
            file_path=row["file_path"],
            thumb_path=row["thumb_path"],
            source_url=row["source_url"],
            publisher=row["publisher"],
            license_note=row["license_note"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            publish_at=row["publish_at"],
            youtube_id=row["youtube_id"],
            error=row["error"],
            release_date=row["release_date"] if "release_date" in keys else None,
            genres=row["genres"] if "genres" in keys else None,
        )
