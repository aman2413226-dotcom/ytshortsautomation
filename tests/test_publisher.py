"""
tests/test_publisher.py
Tests for Step 7: publishAt scheduling, private-first YouTube upload,
thumbnail upload, empty-queue Telegram alert, and failure handling.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock
import pytest

from core.models import VideoStatus
from core.queue import VideoQueue
from publish import publisher as pub_mod
from publish.youtube_upload import next_publish_at_iso, upload_short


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
