"""
publish/publisher.py
Daily publisher job: picks the highest-priority approved video, schedules it
into the next free audience slot, refreshes hashtags, uploads to YouTube,
and alerts on Telegram.
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from core.db import db_session
from core.logger import get_logger
from core.models import Video, VideoStatus
from core.queue import VideoQueue
from publish.youtube_auth import get_youtube_service
from publish.youtube_upload import format_slot_local, next_free_slot_iso, upload_short
from review.telegram_bot import send_alert_sync
from script.metadata import refresh_description_hashtags

log = get_logger(__name__)


def publish_next_approved(
    queue: Optional[VideoQueue] = None,
    *,
    youtube_service=None,
    dry_run: bool = False,
    now: Optional[datetime] = None,
) -> Optional[Video]:
    """
    Pick the highest-priority approved video, find the next free audience slot
    within 7 days, verify it does not exceed `expires_at`, refresh hashtags,
    upload privately with `publishAt`, and transition `scheduled -> published`.
    """
    q = queue or VideoQueue()
    video = q.next_approved_video()

    if video is None:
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
            f"#{video.id} ({video.game_name}) approved."
        )
        log.warning(msg)
        send_alert_sync(msg)
        return None

    # Do not schedule a video after its expiry date
    if video.expires_at:
        slot_dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
        exp_dt = datetime.fromisoformat(video.expires_at.replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if slot_dt > exp_dt:
            msg = (
                f"⚠️ Video #{video.id} ({video.game_name}) would schedule at "
                f"{format_slot_local(publish_at)} which is after its expiry date — skipping."
            )
            log.warning(msg)
            send_alert_sync(msg)
            return None

    # Refresh #NewGames / #UpcomingGames based on the scheduled publish date
    updated_desc = refresh_description_hashtags(
        video.description or "",
        game_name=video.game_name,
        genres=video.genres,
        release_date=video.release_date,
        scheduled_at=publish_at,
    )
    video.description = updated_desc
    with db_session(q.db_path) as conn:
        conn.execute(
            "UPDATE videos SET description = ? WHERE id = ?",
            (updated_desc, video.id),
        )

    try:
        if dry_run:
            youtube_id = f"DRYRUN_YT_{video.id}"
            log.info("Dry-run upload for video #%d (%s) -> %s", video.id, video.game_name, youtube_id)
        else:
            yt = youtube_service or get_youtube_service()
            youtube_id = upload_short(yt, video, publish_at=publish_at)

        q.transition_status(
            video.id,
            VideoStatus.SCHEDULED,
            youtube_id=youtube_id,
            publish_at=publish_at,
        )
        published = q.transition_status(video.id, VideoStatus.PUBLISHED)
        send_alert_sync(
            f"🚀 Scheduled #{published.id}: {published.title or published.game_name}\n"
            f"YouTube ID: {youtube_id}\n"
            f"Final slot: {format_slot_local(publish_at)} ({publish_at})"
        )

    except Exception as exc:
        log.error("Publisher failed for video #%d: %s", video.id, exc)
        q.transition_status(video.id, VideoStatus.FAILED, error=str(exc))
        send_alert_sync(f"❌ Upload failed for video #{video.id} ({video.game_name}): {exc}")
        raise

    # Remove local rendered MP4/JPG once safely uploaded to YouTube (best-effort on Windows)
    for p_str in (published.file_path, published.thumb_path):
        if p_str:
            try:
                Path(p_str).unlink(missing_ok=True)
            except OSError:
                pass
    return published
