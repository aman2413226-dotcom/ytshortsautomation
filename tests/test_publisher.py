"""
tests/test_publisher.py
Tests for Step 7: publishAt scheduling, private-first YouTube upload,
thumbnail upload, empty-queue Telegram alert, and failure handling.
"""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock
import pytest

from core.config import cfg
from core.models import VideoStatus
from core.queue import VideoQueue
from publish import publisher as pub_mod
from publish.youtube_upload import next_free_slot_iso, next_publish_at_iso, upload_short


def _mock_youtube_service(returned_id: str = "YT_ABC_123"):
    yt = MagicMock()
    insert_req = MagicMock()
    insert_req.next_chunk.return_value = (None, {"id": returned_id})
    yt.videos.return_value.insert.return_value = insert_req
    yt.thumbnails.return_value.set.return_value.execute.return_value = {}
    return yt


def test_next_publish_at_iso_rollover():
    # 18:00 Asia/Kolkata == 12:30 UTC
    before_slot = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    iso1 = next_publish_at_iso("18:00", "Asia/Kolkata", now=before_slot)
    assert iso1 == "2026-12-17T12:30:00Z"

    after_slot = datetime(2026, 12, 17, 13, 0, tzinfo=timezone.utc)
    iso2 = next_publish_at_iso("18:00", "Asia/Kolkata", now=after_slot)
    assert iso2 == "2026-12-18T12:30:00Z"


def test_upload_short_private_with_publish_at_and_thumb(tmp_path):
    mp4 = tmp_path / "short.mp4"
    mp4.write_bytes(b"fake mp4 data")
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"fake jpg data")

    q = VideoQueue(db_path=tmp_path / "yt.sqlite", max_stock=30)
    vid = q.enqueue_video(
        game_name="Hades II",
        template="weekly_releases",
        status=VideoStatus.APPROVED,
        title="Hades II: First Look",
        description="Desc\n#Shorts #Gaming",
        tags="Shorts,Gaming,Hades II",
        file_path=str(mp4),
        thumb_path=str(thumb),
    )
    video = q.get_video(vid)
    yt = _mock_youtube_service("YT_999")

    yt_id = upload_short(yt, video, publish_at="2026-12-18T12:30:00Z")
    assert yt_id == "YT_999"

    call_kwargs = yt.videos.return_value.insert.call_args.kwargs
    assert call_kwargs["body"]["status"]["privacyStatus"] == "private"
    assert call_kwargs["body"]["status"]["publishAt"] == "2026-12-18T12:30:00Z"
    assert call_kwargs["body"]["snippet"]["title"] == "Hades II: First Look"
    yt.thumbnails.return_value.set.assert_called_once()


def test_publish_next_approved_fifo_and_empty_alert(tmp_path, monkeypatch):
    alerts: list[str] = []
    monkeypatch.setattr(pub_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)

    q = VideoQueue(db_path=tmp_path / "pub.sqlite", max_stock=30)

    # Empty queue -> skips & sends Telegram alert
    assert pub_mod.publish_next_approved(q) is None
    assert len(alerts) == 1
    assert "no approved videos" in alerts[0].lower()

    mp4 = tmp_path / "short.mp4"
    mp4.write_bytes(b"mp4")
    vid1 = q.enqueue_video(game_name="First", template="weekly_releases", status=VideoStatus.APPROVED, file_path=str(mp4))
    vid2 = q.enqueue_video(game_name="Second", template="weekly_releases", status=VideoStatus.APPROVED, file_path=str(mp4))

    yt = _mock_youtube_service("YT_FIRST")
    res = pub_mod.publish_next_approved(q, youtube_service=yt)
    assert res is not None
    assert res.id == vid1
    assert res.status == VideoStatus.PUBLISHED
    assert res.youtube_id == "YT_FIRST"
    assert q.get_video(vid2).status == VideoStatus.APPROVED


def test_publish_failure_marks_failed_and_alerts(tmp_path, monkeypatch):
    alerts: list[str] = []
    monkeypatch.setattr(pub_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)

    q = VideoQueue(db_path=tmp_path / "fail.sqlite", max_stock=30)
    vid = q.enqueue_video(
        game_name="Broken",
        template="weekly_releases",
        status=VideoStatus.APPROVED,
        file_path=str(tmp_path / "missing.mp4"),
    )

    with pytest.raises(FileNotFoundError):
        pub_mod.publish_next_approved(q, youtube_service=_mock_youtube_service())

    failed = q.get_video(vid)
    assert failed.status == VideoStatus.FAILED
    assert "missing.mp4" in (failed.error or "")
    assert any("failed" in a.lower() for a in alerts)


def test_audience_slots_india_us_and_dst():
    # India: 19:00 Asia/Kolkata = 13:30 UTC daily
    # Dec 17 2026 is a Thursday
    thu_morning = datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc)
    assert next_free_slot_iso(audience="india", now=thu_morning) == "2026-12-17T13:30:00Z"

    # US: Fri-Sun 16:00 America/New_York (EST = UTC-5 -> 21:00 UTC in Dec)
    # From Thursday morning, next US slot must be Friday Dec 18 21:00 UTC
    assert next_free_slot_iso(audience="us", now=thu_morning) == "2026-12-18T21:00:00Z"

    # Daylight saving: July 17 2026 is Friday in EDT (UTC-4 -> 20:00 UTC)
    fri_summer = datetime(2026, 7, 17, 12, 0, tzinfo=timezone.utc)
    assert next_free_slot_iso(audience="us", now=fri_summer) == "2026-07-17T20:00:00Z"


def test_no_double_booking_and_full_week_keeps_approved(tmp_path, monkeypatch):
    alerts: list[str] = []
    monkeypatch.setattr(pub_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)
    monkeypatch.setattr(cfg, "audience", "india")

    q = VideoQueue(db_path=tmp_path / "slots.sqlite", max_stock=30)
    now = datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc)

    # Taken slot for Dec 17 -> next free must be Dec 18
    q.enqueue_video(
        game_name="Already Scheduled",
        template="weekly_releases",
        status=VideoStatus.SCHEDULED,
    )
    from core.db import db_session
    with db_session(q.db_path) as conn:
        conn.execute("UPDATE videos SET publish_at = '2026-12-17T13:30:00Z' WHERE id = 1")

    assert next_free_slot_iso(q.taken_publish_slots(), audience="india", now=now) == "2026-12-18T13:30:00Z"

    # Fill all remaining slots for the next 7 days -> returns None and keeps approved
    for d in range(1, 8):
        slot = f"2026-12-{17 + d:02d}T13:30:00Z"
        vid = q.enqueue_video(game_name=f"S{d}", template="weekly_releases", status=VideoStatus.SCHEDULED)
        with db_session(q.db_path) as conn:
            conn.execute("UPDATE videos SET publish_at = ? WHERE id = ?", (slot, vid))

    mp4 = tmp_path / "short.mp4"
    mp4.write_bytes(b"mp4")
    waiting = q.enqueue_video(
        game_name="Waiting Game",
        template="weekly_releases",
        status=VideoStatus.APPROVED,
        file_path=str(mp4),
    )
    assert pub_mod.publish_next_approved(q, youtube_service=_mock_youtube_service(), now=now) is None
    assert q.get_video(waiting).status == VideoStatus.APPROVED
    assert any("no free publish slot" in a.lower() for a in alerts)


def test_priority_order_unreleased_then_recent_then_oldest(tmp_path):
    today = date(2026, 12, 17)
    q = VideoQueue(db_path=tmp_path / "prio.sqlite", max_stock=30)

    id_old_evergreen = q.enqueue_video(game_name="Old Evergreen", template="trending_top3", status=VideoStatus.APPROVED, release_date="2025-01-01")
    id_recent_5d = q.enqueue_video(game_name="Recent 5d", template="weekly_releases", status=VideoStatus.APPROVED, release_date="2026-12-12")
    id_recent_1d = q.enqueue_video(game_name="Recent 1d", template="weekly_releases", status=VideoStatus.APPROVED, release_date="2026-12-16")
    id_unrel_far = q.enqueue_video(game_name="Unreleased Far", template="coming_soon", status=VideoStatus.APPROVED, release_date="2027-01-20")
    id_unrel_near = q.enqueue_video(game_name="Unreleased Near", template="coming_soon", status=VideoStatus.APPROVED, release_date="2026-12-22")

    assert q.next_approved_video(today=today).id == id_unrel_near
    q.reject_video(id_unrel_near)
    assert q.next_approved_video(today=today).id == id_unrel_far
    q.reject_video(id_unrel_far)
    assert q.next_approved_video(today=today).id == id_recent_1d
    q.reject_video(id_recent_1d)
    assert q.next_approved_video(today=today).id == id_recent_5d
    q.reject_video(id_recent_5d)
    assert q.next_approved_video(today=today).id == id_old_evergreen


def test_do_not_schedule_after_expiry_date_and_try_next(tmp_path, monkeypatch):
    alerts: list[str] = []
    monkeypatch.setattr(pub_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)
    monkeypatch.setattr(cfg, "audience", "india")

    q = VideoQueue(db_path=tmp_path / "exp.sqlite", max_stock=30)
    now = datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc)
    exp_mp4 = tmp_path / "exp.mp4"
    exp_mp4.write_bytes(b"exp")
    ok_mp4 = tmp_path / "ok.mp4"
    ok_mp4.write_bytes(b"ok")

    vid_exp = q.enqueue_video(
        game_name="Expiring Soon",
        template="weekly_releases",
        status=VideoStatus.APPROVED,
        file_path=str(exp_mp4),
        expires_at="2026-12-17T10:00:00Z",  # before 13:30 UTC slot
    )
    vid_ok = q.enqueue_video(
        game_name="Still Valid",
        template="trending_top3",
        status=VideoStatus.APPROVED,
        file_path=str(ok_mp4),
        expires_at=None,
    )

    res = pub_mod.publish_next_approved(q, youtube_service=_mock_youtube_service("YT_OK"), now=now)
    assert res is not None
    assert res.id == vid_ok
    assert res.status == VideoStatus.PUBLISHED
    assert res.youtube_id == "YT_OK"

    # Expired-for-slot video keeps its files and stays approved
    assert q.get_video(vid_exp).status == VideoStatus.APPROVED
    assert exp_mp4.exists()
    assert any("after its expiry date" in a.lower() for a in alerts)


def test_unclear_upload_marked_and_not_retried(tmp_path, monkeypatch):
    alerts: list[str] = []
    monkeypatch.setattr(pub_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)
    monkeypatch.setattr(cfg, "audience", "india")

    q = VideoQueue(db_path=tmp_path / "unclear.sqlite", max_stock=30)
    mp4 = tmp_path / "short.mp4"
    mp4.write_bytes(b"mp4")
    vid = q.enqueue_video(
        game_name="Unclear Game",
        template="weekly_releases",
        status=VideoStatus.APPROVED,
        file_path=str(mp4),
    )

    yt = MagicMock()
    yt.videos.return_value.insert.side_effect = TimeoutError("Socket timed out after upload")

    with pytest.raises(TimeoutError):
        pub_mod.publish_next_approved(q, youtube_service=yt)

    failed = q.get_video(vid)
    assert failed.status == VideoStatus.FAILED
    assert "UPLOAD UNCLEAR" in (failed.error or "")
    assert yt.videos.return_value.insert.call_count == 1
    assert any("will not auto-retry" in a.lower() for a in alerts)


def test_uploading_status_before_upload_and_stuck_after_restart(tmp_path, monkeypatch):
    alerts: list[str] = []
    monkeypatch.setattr(pub_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)
    monkeypatch.setattr(cfg, "audience", "india")

    q = VideoQueue(db_path=tmp_path / "uploading.sqlite", max_stock=30)
    mp4 = tmp_path / "short.mp4"
    mp4.write_bytes(b"mp4")

    # 1. Verify status is UPLOADING in DB while upload_short runs
    vid_ok = q.enqueue_video(
        game_name="Active Upload",
        template="weekly_releases",
        status=VideoStatus.APPROVED,
        file_path=str(mp4),
    )
    seen_statuses: list[VideoStatus] = []

    def _spy_upload(yt, video, publish_at=None):
        seen_statuses.append(q.get_video(video.id).status)
        return "YT_SPY_1"

    monkeypatch.setattr(pub_mod, "upload_short", _spy_upload)
    res = pub_mod.publish_next_approved(q, youtube_service=MagicMock())
    assert seen_statuses == [VideoStatus.UPLOADING]
    assert res.status == VideoStatus.PUBLISHED
    assert res.youtube_id == "YT_SPY_1"

    # 2. Simulate crash leaving a video in UPLOADING after restart -> must alert & never re-upload
    vid_stuck = q.enqueue_video(
        game_name="Interrupted Upload",
        template="weekly_releases",
        status=VideoStatus.UPLOADING,
        file_path=str(mp4),
    )
    handled = pub_mod.check_stuck_uploads(q)
    assert len(handled) == 1
    assert handled[0].id == vid_stuck
    assert q.get_video(vid_stuck).status == VideoStatus.FAILED
    assert any("check youtube studio" in a.lower() and "will not re-upload" in a.lower() for a in alerts)

    # Calling publish_next_approved must not re-upload the stuck video
    assert pub_mod.publish_next_approved(q, youtube_service=MagicMock()) is None


def test_publisher_lock_protects_active_upload_and_releases_on_crash(tmp_path, monkeypatch):
    import subprocess
    import sys
    import time

    alerts: list[str] = []
    monkeypatch.setattr(pub_mod, "send_alert_sync", lambda msg: alerts.append(msg) or True)
    monkeypatch.setattr(cfg, "audience", "india")

    db_file = tmp_path / "lock.sqlite"
    lock_file = tmp_path / "publisher.lock"
    ready_file = tmp_path / "ready.flag"
    q = VideoQueue(db_path=db_file, max_stock=30)
    vid = q.enqueue_video(
        game_name="Active Upload",
        template="weekly_releases",
        status=VideoStatus.UPLOADING,
    )

    # Spawn a separate process that holds the OS lock
    holder_code = (
        "import time\n"
        "from pathlib import Path\n"
        "from publish.publisher import acquire_publisher_lock\n"
        f"p = Path({repr(str(lock_file))})\n"
        f"r = Path({repr(str(ready_file))})\n"
        "with acquire_publisher_lock(p) as ok:\n"
        "    assert ok\n"
        "    r.write_text('locked')\n"
        "    time.sleep(30)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", holder_code])
    try:
        for _ in range(50):
            if ready_file.exists():
                break
            time.sleep(0.1)
        assert ready_file.exists()

        # While another process holds the lock, active upload must NOT be marked stuck/failed
        assert pub_mod.publish_next_approved(q, youtube_service=MagicMock()) is None
        assert q.get_video(vid).status == VideoStatus.UPLOADING
    finally:
        # Simulate crash by killing the lock-holding process
        proc.kill()
        proc.wait(timeout=5)

    # After crash, OS released the lock -> next publisher call detects stuck upload & marks FAILED
    assert pub_mod.publish_next_approved(q, youtube_service=MagicMock()) is None
    assert q.get_video(vid).status == VideoStatus.FAILED
    assert any("still 'uploading'" in a.lower() for a in alerts)
