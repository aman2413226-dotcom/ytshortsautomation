"""
tests/test_hardening.py
Tests for Step 8: expiry of stale videos, retry helper, and disk cleanup.
"""

from datetime import datetime, timedelta, timezone
import os
import time
import pytest

from core import hardening
from core.models import VideoStatus
from core.queue import VideoQueue


def test_retry_call_succeeds_after_transient_errors():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("temporary error")
        return "ok"

    assert hardening.retry_call(flaky, attempts=3, delay=0.01, label="flaky") == "ok"
    assert calls["n"] == 3


def test_retry_call_raises_after_max_attempts():
    def always_fail():
        raise ValueError("permanent")

    with pytest.raises(ValueError, match="permanent"):
        hardening.retry_call(always_fail, attempts=2, delay=0.01, label="fail")


def test_expire_stale_videos_and_delete_files(tmp_path, monkeypatch):
    alerts: list[str] = []
    monkeypatch.setattr(hardening, "send_alert_sync", lambda msg: alerts.append(msg) or True)

    q = VideoQueue(db_path=tmp_path / "exp.sqlite", max_stock=30)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)

    stale_mp4 = tmp_path / "stale.mp4"
    stale_mp4.write_bytes(b"stale")
    fresh_mp4 = tmp_path / "fresh.mp4"
    fresh_mp4.write_bytes(b"fresh")

    v_stale = q.enqueue_video(
        game_name="Old News",
        template="weekly_releases",
        status=VideoStatus.AWAITING_REVIEW,
        file_path=str(stale_mp4),
        expires_at=(now - timedelta(hours=1)).isoformat(),
    )
    v_fresh = q.enqueue_video(
        game_name="Fresh News",
        template="weekly_releases",
        status=VideoStatus.AWAITING_REVIEW,
        file_path=str(fresh_mp4),
        expires_at=(now + timedelta(days=3)).isoformat(),
    )
    v_evergreen = q.enqueue_video(
        game_name="Evergreen",
        template="trending_top3",
        status=VideoStatus.APPROVED,
        expires_at=None,
    )

    expired_count = hardening.expire_stale_videos(q, now=now)
    assert expired_count == 1
    assert q.get_video(v_stale).status == VideoStatus.EXPIRED
    assert not stale_mp4.exists()

    assert q.get_video(v_fresh).status == VideoStatus.AWAITING_REVIEW
    assert fresh_mp4.exists()
    assert q.get_video(v_evergreen).status == VideoStatus.APPROVED
    assert len(alerts) == 1


def test_cleanup_disk_removes_old_raw_and_cache(tmp_path):
    raw_dir = tmp_path / "raw"
    cache_dir = tmp_path / "cache"
    raw_dir.mkdir()
    cache_dir.mkdir()

    old_raw = raw_dir / "old.mp4"
    old_raw.write_bytes(b"old")
    new_raw = raw_dir / "new.mp4"
    new_raw.write_bytes(b"new")

    old_ts = time.time() - (48 * 3600)
    os.utime(old_raw, (old_ts, old_ts))

    deleted = hardening.cleanup_disk(tmp_path, raw_max_age_hours=24.0)
    assert deleted == 1
    assert not old_raw.exists()
    assert new_raw.exists()
