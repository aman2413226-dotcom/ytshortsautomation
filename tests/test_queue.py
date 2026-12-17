"""
tests/test_queue.py
Tests for Step 1: SQLite persistence, 30-cap stock logic, status transitions,
and fake producer/publisher loops.
"""

import pytest

from core.models import VideoStatus
from core.queue import VideoQueue
from main import run_producer_once, run_publisher_once


def _add_video(
    q: VideoQueue,
    name: str = "Test Game",
    status: VideoStatus = VideoStatus.AWAITING_REVIEW,
) -> int:
    return q.enqueue_video(
        game_id=f"g-{name}",
        game_name=name,
        template="weekly_releases",
        status=status,
    )


def test_producer_fills_to_30_and_stops(tmp_path):
    db_file = tmp_path / "test.sqlite"
    q = VideoQueue(db_path=db_file, max_stock=30)

    produced = 0
    while run_producer_once(q):
        produced += 1
        assert produced <= 35  # safety guard against infinite loop

    assert produced == 30
    assert q.stock_count() == 30
    assert q.can_produce() is False
    # Subsequent call is a no-op
    assert run_producer_once(q) is False
    assert q.stock_count() == 30


def test_reject_or_publish_opens_slot_and_resumes(tmp_path):
    db_file = tmp_path / "test.sqlite"
    q = VideoQueue(db_path=db_file, max_stock=30)

    for _ in range(30):
        assert run_producer_once(q) is True

    assert q.can_produce() is False

    # Rejecting video #1 frees 1 slot
    q.reject_video(1)
    assert q.stock_count() == 29
    assert q.can_produce() is True
    assert run_producer_once(q) is True
    assert q.stock_count() == 30

    # Approving & publishing video #2 frees 1 slot
    q.approve_video(2)
    assert q.stock_count() == 30  # approved still counts as stock
    assert q.can_produce() is False

    assert run_publisher_once(q) is True
    assert q.get_video(2).status == VideoStatus.PUBLISHED
    assert q.stock_count() == 29
    assert q.can_produce() is True
    assert run_producer_once(q) is True
    assert q.stock_count() == 30


def test_stock_excludes_non_stock_statuses(tmp_path):
    q = VideoQueue(db_path=tmp_path / "test.sqlite", max_stock=30)

    _add_video(q, "G1", VideoStatus.AWAITING_REVIEW)
    _add_video(q, "G2", VideoStatus.APPROVED)
    _add_video(q, "G3", VideoStatus.REJECTED)
    _add_video(q, "G4", VideoStatus.FAILED)
    _add_video(q, "G5", VideoStatus.EXPIRED)
    _add_video(q, "G6", VideoStatus.PUBLISHED)
    _add_video(q, "G7", VideoStatus.DISCOVERED)

    assert q.stock_count() == 2


def test_publisher_picks_oldest_approved_fifo(tmp_path):
    q = VideoQueue(db_path=tmp_path / "test.sqlite", max_stock=30)

    id1 = _add_video(q, "First", VideoStatus.AWAITING_REVIEW)
    id2 = _add_video(q, "Second", VideoStatus.AWAITING_REVIEW)
    id3 = _add_video(q, "Third", VideoStatus.AWAITING_REVIEW)

    # Approve out of order: id2 then id1 (id3 stays awaiting_review)
    q.approve_video(id2)
    q.approve_video(id1)

    oldest = q.next_approved_video()
    assert oldest is not None
    assert oldest.id == id1

    assert run_publisher_once(q) is True
    assert q.get_video(id1).status == VideoStatus.PUBLISHED

    next_up = q.next_approved_video()
    assert next_up is not None
    assert next_up.id == id2

    assert run_publisher_once(q) is True
    assert q.get_video(id2).status == VideoStatus.PUBLISHED

    # Nothing left approved
    assert q.next_approved_video() is None
    assert run_publisher_once(q) is False
    assert q.get_video(id3).status == VideoStatus.AWAITING_REVIEW


def test_persistence_across_restart(tmp_path):
    db_file = tmp_path / "persist.sqlite"
    q1 = VideoQueue(db_path=db_file, max_stock=30)
    vid = _add_video(q1, "Elden Ring", VideoStatus.AWAITING_REVIEW)
    q1.approve_video(vid)

    # Simulate process restart with a brand new VideoQueue instance
    q2 = VideoQueue(db_path=db_file, max_stock=30)
    assert q2.stock_count() == 1
    loaded = q2.get_video(vid)
    assert loaded is not None
    assert loaded.game_name == "Elden Ring"
    assert loaded.status == VideoStatus.APPROVED


def test_invalid_status_transition_raises(tmp_path):
    q = VideoQueue(db_path=tmp_path / "test.sqlite", max_stock=30)
    vid = _add_video(q, "Game", VideoStatus.DISCOVERED)

    with pytest.raises(ValueError):
        q.transition_status(vid, VideoStatus.PUBLISHED)

    # Failed is allowed from any non-terminal state
    q.transition_status(vid, VideoStatus.FAILED, error="boom")
    assert q.get_video(vid).error == "boom"

    # Cannot transition out of terminal FAILED state
    with pytest.raises(ValueError):
        q.transition_status(vid, VideoStatus.APPROVED)


def test_failed_games_retried_up_to_3_times_while_queued_skipped(tmp_path):
    q = VideoQueue(db_path=tmp_path / "retry_games.sqlite", max_stock=30)

    # 1 and 2 failures -> still retryable (not in queued_game_ids)
    f1 = q.enqueue_video(game_id="igdb:10", game_name="Flaky", template="weekly_releases", status=VideoStatus.FAILED)
    assert "igdb:10" not in q.queued_game_ids()

    q.enqueue_video(game_id="igdb:10", game_name="Flaky", template="weekly_releases", status=VideoStatus.FAILED)
    assert "igdb:10" not in q.queued_game_ids()

    # 3rd failure -> skipped
    q.enqueue_video(game_id="igdb:10", game_name="Flaky", template="weekly_releases", status=VideoStatus.FAILED)
    assert "igdb:10" in q.queued_game_ids()

    # Queued or published games are always skipped
    q.enqueue_video(game_id="igdb:20", game_name="Queued", template="weekly_releases", status=VideoStatus.AWAITING_REVIEW)
    q.enqueue_video(game_id="igdb:30", game_name="Done", template="weekly_releases", status=VideoStatus.PUBLISHED)
    skipped = q.queued_game_ids()
    assert "igdb:20" in skipped
    assert "igdb:30" in skipped
