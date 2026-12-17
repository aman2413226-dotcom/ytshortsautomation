"""
publish/publisher.py
Daily publisher job: picks the highest-priority approved video, schedules it
into the next free audience slot, refreshes hashtags, uploads to YouTube,
and alerts on Telegram. Never auto-retries an unclear upload.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Iterator, Optional

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from core.db import db_session
from core.logger import get_logger
from core.models import Video, VideoStatus
from core.queue import VideoQueue
from publish.youtube_auth import get_youtube_service
from publish.youtube_upload import format_slot_local, next_free_slot_iso, upload_short
from review.telegram_bot import send_alert_sync
from script.metadata import refresh_description_hashtags

log = get_logger(__name__)


@contextmanager
def acquire_publisher_lock(lock_path: Path) -> Iterator[bool]:
    """
    Non-blocking OS-level file lock so only one publisher process can run at a time.
    Automatically released by the OS kernel if the holding process crashes or exits.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a+b")
    acquired = False
    try:
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if sys.platform == "win32":
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                f.seek(0)
                if sys.platform == "win32":
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        f.close()


def check_stuck_uploads(queue: Optional[VideoQueue] = None) -> list[Video]:
    """
    Detect any videos still in `uploading` (e.g. after a crash/restart),
    mark them `failed` so they are never re-uploaded automatically,
    and alert the user to check YouTube Studio.
    """
    q = queue or VideoQueue()
    stuck = q.list_videos(status=VideoStatus.UPLOADING)
    handled: list[Video] = []
    for v in stuck:
        updated = q.transition_status(
            v.id,
            VideoStatus.FAILED,
            error="Interrupted while uploading — check YouTube Studio manually before re-uploading.",
        )
        msg = (
            f"⚠️ Video #{v.id} ({v.game_name}) was still 'uploading' after a restart — "
            "please check YouTube Studio manually (will NOT re-upload automatically)."
        )
        log.warning(msg)
        send_alert_sync(msg)
        handled.append(updated)
    return handled


def publish_next_approved(
    queue: Optional[VideoQueue] = None,
    *,
    youtube_service=None,
    dry_run: bool = False,
    now: Optional[datetime] = None,
) -> Optional[Video]:
    """
    Pick the highest-priority approved video whose `expires_at` is not before
    the next free audience slot within 7 days, refresh hashtags, mark `uploading`,
    upload privately with `publishAt`, and save `youtube_id` immediately.
    """
    q = queue or VideoQueue()
    lock_path = q.db_path.parent / "publisher.lock"
    with acquire_publisher_lock(lock_path) as got_lock:
        if not got_lock:
            log.warning("Another publisher process holds %s — skipping.", lock_path)
            return None

        check_stuck_uploads(q)
        candidates = q.list_approved_prioritized(
            today=now.date() if now is not None else None
        )

        if not candidates:
            msg = (
                f"⚠️ Publisher skipped: no approved videos in queue "
                f"(stock={q.stock_count()}/{q.max_stock})."
            )
            log.warning(msg)
            send_alert_sync(msg)
            return None

        taken = q.taken_publish_slots()
        publish_at = next_free_slot_iso(taken, now=now)
        if publish_at is None:
            msg = (
                f"⏳ No free publish slot in the next 7 days — keeping "
                f"#{candidates[0].id} ({candidates[0].game_name}) approved."
            )
            log.warning(msg)
            send_alert_sync(msg)
            return None

        slot_dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
        chosen: Optional[Video] = None
        for candidate in candidates:
            if candidate.expires_at:
                exp_dt = datetime.fromisoformat(candidate.expires_at.replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if slot_dt > exp_dt:
                    # Alert, keep its files intact, and try the next approved video
                    msg = (
                        f"⚠️ Video #{candidate.id} ({candidate.game_name}) would schedule at "
                        f"{format_slot_local(publish_at)} after its expiry date — keeping files and trying next."
                    )
                    log.warning(msg)
                    send_alert_sync(msg)
                    continue
            chosen = candidate
            break

        if chosen is None:
            return None

        # Refresh #NewGames / #UpcomingGames based on the scheduled publish date
        updated_desc = refresh_description_hashtags(
            chosen.description or "",
            game_name=chosen.game_name,
            genres=chosen.genres,
            release_date=chosen.release_date,
            scheduled_at=publish_at,
        )
        chosen.description = updated_desc
        with db_session(q.db_path) as conn:
            conn.execute(
                "UPDATE videos SET description = ? WHERE id = ?",
                (updated_desc, chosen.id),
            )

        q.transition_status(chosen.id, VideoStatus.UPLOADING)
        try:
            if dry_run:
                youtube_id = f"DRYRUN_YT_{chosen.id}"
                log.info("Dry-run upload for video #%d (%s) -> %s", chosen.id, chosen.game_name, youtube_id)
            else:
                yt = youtube_service or get_youtube_service()
                youtube_id = upload_short(yt, chosen, publish_at=publish_at)

            # Save youtube_id immediately as soon as upload succeeds
            q.transition_status(
                chosen.id,
                VideoStatus.SCHEDULED,
                youtube_id=youtube_id,
                publish_at=publish_at,
            )
        except Exception as exc:
            log.error("Upload result unclear/failed for video #%d: %s", chosen.id, exc)
            q.transition_status(
                chosen.id,
                VideoStatus.FAILED,
                error=f"UPLOAD UNCLEAR — check YouTube Studio before re-uploading: {exc}",
            )
            send_alert_sync(
                f"⚠️ Upload failed / result unclear for #{chosen.id} ({chosen.game_name}) — "
                f"check YouTube Studio manually (will NOT auto-retry): {exc}"
            )
            raise

        published = q.transition_status(chosen.id, VideoStatus.PUBLISHED)
        send_alert_sync(
            f"🚀 Scheduled #{published.id}: {published.title or published.game_name}\n"
            f"YouTube ID: {youtube_id}\n"
            f"Final slot: {format_slot_local(publish_at)} ({publish_at})"
        )

        # Remove local rendered MP4/JPG once safely uploaded to YouTube (best-effort on Windows)
        for p_str in (published.file_path, published.thumb_path):
            if p_str:
                try:
                    Path(p_str).unlink(missing_ok=True)
                except OSError:
                    pass
        return published
