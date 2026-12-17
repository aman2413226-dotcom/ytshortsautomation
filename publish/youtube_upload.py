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


def get_audience_slot(audience: Optional[str] = None) -> tuple[str, list[int], str]:
    """Return `(timezone_name, allowed_weekdays, time_str)` for the active audience."""
    key = (audience or cfg.audience or "india").lower()
    slot_cfg = cfg.publisher_slots.get(key) or {}
    tz_name = str(slot_cfg.get("timezone", cfg.timezone))
    days = [int(d) for d in slot_cfg.get("days", [0, 1, 2, 3, 4, 5, 6])]
    time_str = str(slot_cfg.get("time", cfg.publish_time))
    return tz_name, days, time_str


def format_slot_local(utc_iso: str, audience: Optional[str] = None) -> str:
    """Format a UTC ISO timestamp in the active audience's local timezone."""
    tz_name, _, _ = get_audience_slot(audience)
    tz = ZoneInfo(tz_name)
    dt_utc = datetime.fromisoformat(utc_iso.replace("Z", "+00:00"))
    dt_local = dt_utc.astimezone(tz)
    return dt_local.strftime("%a %b %d, %H:%M %Z")


def next_free_slot_iso(
    taken_slots: Optional[set[str]] = None,
    *,
    audience: Optional[str] = None,
    now: Optional[datetime] = None,
    search_days: int = 7,
) -> Optional[str]:
    """
    Find the earliest free audience publish slot within the next `search_days` days.
    Uses ZoneInfo per calendar date so daylight saving transitions are handled accurately.
    Returns None if every slot in the window is already taken.
    """
    tz_name, allowed_days, time_str = get_audience_slot(audience)
    tz = ZoneInfo(tz_name)
    hour_str, minute_str = time_str.split(":")
    taken = taken_slots or set()

    ref_utc = now or datetime.now(timezone.utc)
    ref_local = ref_utc.astimezone(tz)
    cutoff_utc = ref_utc + timedelta(days=search_days)

    for day_offset in range(search_days + 2):
        candidate_date = ref_local.date() + timedelta(days=day_offset)
        if candidate_date.weekday() not in allowed_days:
            continue
        # Construct naive local time and attach ZoneInfo so DST offset matches candidate_date
        candidate_local = datetime(
            candidate_date.year,
            candidate_date.month,
            candidate_date.day,
            int(hour_str),
            int(minute_str),
            0,
            tzinfo=tz,
        )
        candidate_utc = candidate_local.astimezone(timezone.utc)
        if candidate_utc <= ref_utc + timedelta(minutes=15):
            continue
        if candidate_utc > cutoff_utc:
            break
        iso = candidate_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        if iso not in taken:
            return iso

    return None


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
    target_local = datetime(
        ref_local.year,
        ref_local.month,
        ref_local.day,
        int(hour_str),
        int(minute_str),
        0,
        tzinfo=tz,
    )
    if target_local <= ref_local + timedelta(minutes=15):
        next_day = ref_local.date() + timedelta(days=1)
        target_local = datetime(
            next_day.year,
            next_day.month,
            next_day.day,
            int(hour_str),
            int(minute_str),
            0,
            tzinfo=tz,
        )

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
