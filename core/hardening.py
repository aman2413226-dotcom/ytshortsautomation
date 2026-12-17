"""
core/hardening.py
Step 8: Expiry of stale time-sensitive videos, retry helper, and disk cleanup.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import time
from typing import Callable, Optional, TypeVar

from core.config import cfg
from core.db import db_session
from core.logger import get_logger
from core.models import VideoStatus
from core.queue import VideoQueue
from review.telegram_bot import send_alert_sync

log = get_logger(__name__)

T = TypeVar("T")


def retry_call(
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    delay: float = 2.0,
    label: str = "operation",
) -> T:
    """
    Execute `fn()` up to `attempts` times with exponential backoff.
    Logs each failure clearly and re-raises the final exception.
    """
    last_exc: Optional[Exception] = None
    for attempt in range(1, max(1, attempts) + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt < attempts:
                wait = delay * (2 ** (attempt - 1))
                log.warning(
                    "%s failed (attempt %d/%d): %s — retrying in %.1fs",
                    label,
                    attempt,
                    attempts,
                    exc,
                    wait,
                )
                time.sleep(wait)
            else:
                log.error("%s failed after %d attempts: %s", label, attempts, exc)
    assert last_exc is not None
    raise last_exc


def expire_stale_videos(
    queue: Optional[VideoQueue] = None,
    *,
    now: Optional[datetime] = None,
) -> int:
    """
    Mark queued videos whose `expires_at` has passed as `expired`,
    delete their output/thumbnail files, and alert on Telegram.
    Returns the number of expired videos.
    """
    q = queue or VideoQueue()
    ref_iso = (now or datetime.now(timezone.utc)).isoformat()
    active_statuses = (
        VideoStatus.DISCOVERED.value,
        VideoStatus.FETCHED.value,
        VideoStatus.CLIPPED.value,
        VideoStatus.EDITED.value,
        VideoStatus.AWAITING_REVIEW.value,
        VideoStatus.APPROVED.value,
    )
    placeholders = ",".join("?" for _ in active_statuses)

    with db_session(q.db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT id, game_name, file_path, thumb_path
            FROM videos
            WHERE status IN ({placeholders})
              AND expires_at IS NOT NULL
              AND expires_at <= ?
            """,
            (*active_statuses, ref_iso),
        ).fetchall()

    expired_names: list[str] = []
    for row in rows:
        vid = int(row["id"])
        q.transition_status(vid, VideoStatus.EXPIRED, error="Expired in queue")
        for col in ("file_path", "thumb_path"):
            p_str = row[col]
            if p_str:
                Path(p_str).unlink(missing_ok=True)
        expired_names.append(f"#{vid} ({row['game_name']})")

    if expired_names:
        msg = f"🧹 Expired {len(expired_names)} stale video(s): {', '.join(expired_names)}"
        log.info(msg)
        send_alert_sync(msg)

    return len(expired_names)


def cleanup_disk(
    data_dir: Optional[Path] = None,
    *,
    queue: Optional[VideoQueue] = None,
    raw_max_age_hours: float = 24.0,
    clips_max_age_hours: float = 24.0,
    cache_max_age_days: float = 7.0,
) -> int:
    """
    Remove leftover raw downloads, old intermediate clips, stale API cache files,
    and output MP4/JPG files for already published/rejected/failed videos.
    Returns the count of deleted files.
    """
    base = data_dir or cfg.data_dir
    now_ts = time.time()
    deleted = 0

    for sub_name, max_age_sec in (
        ("raw", raw_max_age_hours * 3600),
        ("clips", clips_max_age_hours * 3600),
        ("cache", cache_max_age_days * 86400),
    ):
        sub_dir = base / sub_name
        if sub_dir.exists():
            for item in sub_dir.iterdir():
                if item.is_file() and (now_ts - item.stat().st_mtime) > max_age_sec:
                    try:
                        item.unlink(missing_ok=True)
                        deleted += 1
                    except OSError:
                        pass

    if queue is not None:
        done_statuses = (
            VideoStatus.PUBLISHED.value,
            VideoStatus.REJECTED.value,
            VideoStatus.FAILED.value,
            VideoStatus.EXPIRED.value,
        )
        placeholders = ",".join("?" for _ in done_statuses)
        with db_session(queue.db_path) as conn:
            rows = conn.execute(
                f"SELECT file_path, thumb_path FROM videos WHERE status IN ({placeholders})",
                done_statuses,
            ).fetchall()
        for row in rows:
            for col in ("file_path", "thumb_path"):
                p_str = row[col]
                if p_str:
                    p = Path(p_str)
                    if p.exists():
                        try:
                            p.unlink(missing_ok=True)
                            deleted += 1
                        except OSError:
                            pass

    if deleted:
        log.info("Disk cleanup removed %d old file(s).", deleted)
    return deleted


def default_expiry_iso(template_name: str, now: Optional[datetime] = None) -> Optional[str]:
    """
    Return an ISO expiry timestamp for time-sensitive templates, or None for evergreen.
    """
    if template_name in ("weekly_releases", "coming_soon"):
        ref = now or datetime.now(timezone.utc)
        return (ref + timedelta(days=cfg.expiry_days)).isoformat()
    return None
