"""
tests/test_telegram.py
Tests for Step 6: Telegram review keyboard, Approve/Reject/Edit Title callbacks,
and queue slot freeing on rejection.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from core.config import cfg
from core.models import VideoStatus
from core.queue import VideoQueue
from review.telegram_bot import (
    build_review_keyboard,
    handle_callback,
    handle_title_reply,
)


def _make_callback_update(chat_id: str, data: str, has_caption: bool = True):
    msg = SimpleNamespace(
        caption="preview" if has_caption else None,
        text=None if has_caption else "preview",
        reply_text=AsyncMock(),
    )
    query = SimpleNamespace(
        data=data,
        message=msg,
        answer=AsyncMock(),
        edit_message_caption=AsyncMock(),
        edit_message_text=AsyncMock(),
    )
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=int(chat_id)),
        callback_query=query,
    )


def test_build_review_keyboard():
    kb = build_review_keyboard(7)
    buttons = [btn.callback_data for row in kb.inline_keyboard for btn in row]
    assert buttons == ["approve:7", "reject:7", "edit_title:7"]


@pytest.mark.asyncio
async def test_approve_and_reject_callbacks(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "telegram_chat_id", "123456")
    q = VideoQueue(db_path=tmp_path / "tg.sqlite", max_stock=30)

    vid1 = q.enqueue_video(game_name="Game A", template="weekly_releases", status=VideoStatus.AWAITING_REVIEW)
    vid2 = q.enqueue_video(game_name="Game B", template="weekly_releases", status=VideoStatus.AWAITING_REVIEW)
    assert q.stock_count() == 2

    ctx = SimpleNamespace(user_data={})

    # Approve vid1
    upd_app = _make_callback_update("123456", f"approve:{vid1}")
    await handle_callback(upd_app, ctx, q)
    assert q.get_video(vid1).status == VideoStatus.APPROVED
    assert q.stock_count() == 2  # approved still counts as stock

    # Reject vid2 -> frees up a slot
    upd_rej = _make_callback_update("123456", f"reject:{vid2}")
    await handle_callback(upd_rej, ctx, q)
    assert q.get_video(vid2).status == VideoStatus.REJECTED
    assert q.stock_count() == 1


@pytest.mark.asyncio
async def test_edit_title_callback_and_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "telegram_chat_id", "123456")
    q = VideoQueue(db_path=tmp_path / "tg.sqlite", max_stock=30)
    vid = q.enqueue_video(
        game_name="Hades II",
        template="weekly_releases",
        status=VideoStatus.AWAITING_REVIEW,
        title="Old Title",
    )
    ctx = SimpleNamespace(user_data={})

    # Step 1: press Edit Title
    upd_edit = _make_callback_update("123456", f"edit_title:{vid}")
    await handle_callback(upd_edit, ctx, q)
    assert ctx.user_data["editing_video_id"] == vid

    # Step 2: user replies with new title
    upd_reply = SimpleNamespace(
        effective_chat=SimpleNamespace(id=123456),
        message=SimpleNamespace(
            text="Hades II: Huge New Update!",
            reply_text=AsyncMock(),
        ),
    )
    await handle_title_reply(upd_reply, ctx, q)
    assert q.get_video(vid).title == "Hades II: Huge New Update!"
    assert "editing_video_id" not in ctx.user_data


def test_send_alert_sync_never_raises_on_failure(monkeypatch):
    from review import telegram_bot as tg_mod

    monkeypatch.setattr(cfg, "telegram_bot_token", "123456:FAKE_TOKEN_FOR_TEST")
    monkeypatch.setattr(cfg, "telegram_chat_id", "999999")

    async def _boom(text, bot=None):
        raise RuntimeError("Telegram API unreachable")

    monkeypatch.setattr(tg_mod, "send_alert", _boom)
    assert tg_mod.send_alert_sync("important alert") is False
