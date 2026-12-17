"""
publish/youtube_upload.py
Uploads a Short MP4 to YouTube as private with `publishAt` scheduling.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from googleapiclient.http import MediaFileUpload

from core.config import cfg
from core.logger import get_logger
from core.models import Video

log = get_logger(__name__)


def next_publish_at_iso(
    publish_time: Optional[str] = None,
    timezone_name: Optional[str] = None,
    now: Optional[datetime] = None,
) -> str:
    """
    Compute the next `publishAt` timestamp in UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`).
    If today's slot has already passed (or is < 15 min away), schedules for tomorrow.
    """
    tz = ZoneInfo(timezone_name or cfg.timezone)
    time_str = publish_time or cfg.publish_time
    hour_str, minute_str = time_str.split(":")

    ref_utc = now or datetime.now(timezone.utc)
    ref_local = ref_utc.astimezone(tz)
    target_local = ref_local.replace(
        hour=int(hour_str),
        minute=int(minute_str),
        second=0,
        microsecond=0,
    )
    if target_local <= ref_local + timedelta(minutes=15):
        target_local += timedelta(days=1)

    return target_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def upload_short(
    youtube,
    video: Video,
    publish_at: Optional[str] = None,
) -> str:
    """
    Upload `video` as `private` with `publishAt` set, plus title, description,
    tags, and optional thumbnail. Returns the uploaded YouTube video ID.
    """
    if not video.file_path or not Path(video.file_path).exists():
        raise FileNotFoundError(
            f"Video file missing for video #{video.id}: {video.file_path}"
        )

    scheduled_time = publish_at or next_publish_at_iso()
    tags_list = [t.strip() for t in (video.tags or "").split(",") if t.strip()]

    body = {
        "snippet": {
            "title": (video.title or video.game_name)[:100],
            "description": video.description or "",
            "tags": tags_list,
            "categoryId": cfg.yt_category_id,
            "defaultLanguage": cfg.yt_language,
        },
        "status": {
            # Always upload private first so copyright checks can run before publishAt
            "privacyStatus": "private",
            "publishAt": scheduled_time,
            "selfDeclaredMadeForKids": cfg.yt_made_for_kids,
        },
    }

    media = MediaFileUpload(
        video.file_path,
        chunksize=4 * 1024 * 1024,
        resumable=True,
        mimetype="video/mp4",
    )

    log.info("Uploading video #%d (%s) to YouTube...", video.id, video.game_name)
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            log.debug("Upload progress: %d%%", int(status.progress() * 100))

    youtube_id = response["id"]
    log.info("Uploaded video #%d -> YouTube ID %s (publishAt=%s)", video.id, youtube_id, scheduled_time)

    # Upload custom thumbnail if available
    if video.thumb_path and Path(video.thumb_path).exists():
        try:
            thumb_media = MediaFileUpload(video.thumb_path, mimetype="image/jpeg")
            youtube.thumbnails().set(
                videoId=youtube_id,
                media_body=thumb_media,
            ).execute()
            log.info("Uploaded thumbnail for YouTube ID %s", youtube_id)
        except Exception as exc:
            log.warning("Thumbnail upload failed for %s (non-fatal): %s", youtube_id, exc)

    return youtube_id
