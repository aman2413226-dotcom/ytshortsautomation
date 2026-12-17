"""
publish/publisher.py
Daily publisher job: takes the oldest approved video, uploads it to YouTube,
updates SQLite status, and alerts on Telegram if the queue is empty or fails.
"""

from pathlib import Path
from typing import Optional

from core.logger import get_logger
from core.models import Video, VideoStatus
from core.queue import VideoQueue
from publish.youtube_auth import get_youtube_service
from publish.youtube_upload import next_publish_at_iso, upload_short
from review.telegram_bot import send_alert_sync

log = get_logger(__name__)


def publish_next_approved(
    queue: Optional[VideoQueue] = None,
    *,
    youtube_service=None,
    dry_run: bool = False,
) -> Optional[Video]:
    """
    Pick the oldest approved video, upload it privately with `publishAt`,
    and transition `approved -> scheduled -> published`.
    If nothing is approved, skip and alert on Telegram.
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

    publish_at = next_publish_at_iso()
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
            f"Publish at: {publish_at}"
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
