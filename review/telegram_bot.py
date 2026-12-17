"""
review/telegram_bot.py
Telegram approval interface: sends video previews with Approve / Reject / Edit Title
buttons and updates video statuses/titles in SQLite asynchronously.
"""

import asyncio
import html
from pathlib import Path
from typing import Optional

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import NetworkError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from core.config import cfg
from core.logger import get_logger
from core.models import Video
from core.queue import VideoQueue

log = get_logger(__name__)


def is_telegram_configured() -> bool:
    token = cfg.telegram_bot_token.strip()
    chat_id = cfg.telegram_chat_id.strip()
    if not token or not chat_id:
        return False
    if "your_" in token or "your_" in chat_id:
        return False
    return True


def build_review_keyboard(video_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Approve", callback_data=f"approve:{video_id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"reject:{video_id}"),
            ],
            [
                InlineKeyboardButton("✏️ Edit Title", callback_data=f"edit_title:{video_id}"),
            ],
        ]
    )


def _format_caption(video: Video, expected_slot: Optional[str] = None) -> str:
    game = html.escape(video.game_name)
    title = html.escape(video.title or video.game_name)
    pub = html.escape(video.publisher or "Unknown")
    tpl = html.escape(video.template)
    slot_line = f"\n📅 <b>Expected slot</b>: {html.escape(expected_slot)}" if expected_slot else ""
    return (
        f"🎮 <b>Video #{video.id}</b>: {game}\n"
        f"📝 <b>Title</b>: {title}\n"
        f"🏢 <b>Publisher</b>: {pub}\n"
        f"🎬 <b>Template</b>: {tpl}"
        f"{slot_line}"
    )[:1024]


async def send_preview(
    video: Video,
    bot: Optional[Bot] = None,
    queue: Optional[VideoQueue] = None,
) -> bool:
    """Send a video preview (or text fallback) with Approve/Reject/Edit buttons."""
    if not is_telegram_configured() and bot is None:
        log.warning("Telegram not configured — skipping preview for video #%d.", video.id)
        return False

    from publish.youtube_upload import format_slot_local, next_free_slot_iso

    q = queue or VideoQueue()
    slot_iso = next_free_slot_iso(q.taken_publish_slots())
    expected_slot = format_slot_local(slot_iso) if slot_iso else "No free slot in next 7 days"

    client = bot or Bot(token=cfg.telegram_bot_token)
    keyboard = build_review_keyboard(video.id)
    caption = _format_caption(video, expected_slot=expected_slot)
    media_path = Path(video.file_path) if video.file_path else None

    if media_path and media_path.exists():
        with open(media_path, "rb") as f:
            await client.send_video(
                chat_id=cfg.telegram_chat_id,
                video=f,
                caption=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
                read_timeout=60,
                write_timeout=120,
                connect_timeout=30,
            )
    else:
        await client.send_message(
            chat_id=cfg.telegram_chat_id,
            text=caption,
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    log.info("Sent Telegram review preview for video #%d (%s).", video.id, video.game_name)
    return True


def send_preview_sync(video: Video) -> bool:
    """Synchronous wrapper around `send_preview` for scheduler/CLI calls."""
    if not is_telegram_configured():
        log.warning("Telegram not configured — skipping preview for video #%d.", video.id)
        return False
    return asyncio.run(send_preview(video))


async def send_alert(text: str, bot: Optional[Bot] = None) -> bool:
    """Send a plain status or error alert to the configured Telegram chat."""
    if not is_telegram_configured() and bot is None:
        log.warning("Telegram not configured — alert suppressed: %s", text)
        return False
    client = bot or Bot(token=cfg.telegram_bot_token)
    await client.send_message(chat_id=cfg.telegram_chat_id, text=text)
    return True


def send_alert_sync(text: str) -> bool:
    """Synchronous wrapper around `send_alert` that never raises on failure."""
    if not is_telegram_configured():
        log.warning("Telegram not configured — alert suppressed: %s", text)
        return False
    try:
        return asyncio.run(send_alert(text))
    except Exception as exc:
        log.warning("Failed to send Telegram alert (%s): %s", exc, text)
        return False


def _is_authorized(update: Update) -> bool:
    chat = update.effective_chat
    if chat is None:
        return False
    return str(chat.id) == str(cfg.telegram_chat_id).strip()


async def handle_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    queue: VideoQueue,
) -> None:
    """Handle Approve, Reject, and Edit Title inline button presses."""
    query = update.callback_query
    if query is None:
        return
    if not _is_authorized(update):
        await query.answer("Unauthorized chat.", show_alert=True)
        return

    await query.answer()
    data = query.data or ""
    if ":" not in data:
        return

    action, id_str = data.split(":", 1)
    try:
        video_id = int(id_str)
    except ValueError:
        return

    try:
        if action == "approve":
            v = queue.approve_video(video_id)
            msg = f"✅ Approved #{v.id}: {v.title or v.game_name}\nStock: {queue.stock_count()}/{queue.max_stock}"
            await _edit_reply(query, msg)
        elif action == "reject":
            v = queue.reject_video(video_id)
            for p_str in (v.file_path, v.thumb_path):
                if p_str:
                    Path(p_str).unlink(missing_ok=True)
            msg = f"❌ Rejected #{v.id}: {v.game_name}\nSlot freed — Stock: {queue.stock_count()}/{queue.max_stock}"
            await _edit_reply(query, msg)
        elif action == "edit_title":
            context.user_data["editing_video_id"] = video_id
            await query.message.reply_text(
                f"✏️ Reply with the new title (max 70 chars) for video #{video_id}:"
            )
    except (KeyError, ValueError) as exc:
        await query.message.reply_text(f"⚠️ {exc}")


async def _edit_reply(query, text: str) -> None:
    """Update either caption (for video messages) or text (for text messages)."""
    if query.message and query.message.caption is not None:
        await query.edit_message_caption(caption=text, reply_markup=None)
    else:
        await query.edit_message_text(text=text, reply_markup=None)


async def handle_title_reply(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    queue: VideoQueue,
) -> None:
    """Apply a user-submitted title when editing_video_id is active."""
    if not _is_authorized(update) or update.message is None:
        return

    video_id = context.user_data.pop("editing_video_id", None)
    if video_id is None:
        return

    new_title = (update.message.text or "").strip()
    try:
        v = queue.update_title(int(video_id), new_title)
        await update.message.reply_text(
            f"✅ Updated title for #{v.id}:\n{v.title}",
            reply_markup=build_review_keyboard(v.id),
        )
    except (KeyError, ValueError) as exc:
        await update.message.reply_text(f"⚠️ Could not update title: {exc}")


async def _handle_bot_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, NetworkError):
        log.warning("Telegram polling network hiccup: %s", context.error)
    else:
        log.error("Telegram bot error: %s", context.error)


def create_application(queue: Optional[VideoQueue] = None) -> Application:
    """Build the python-telegram-bot Application wired to `queue`."""
    if not is_telegram_configured():
        raise EnvironmentError(
            "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set in .env"
        )

    q = queue or VideoQueue()
    app = Application.builder().token(cfg.telegram_bot_token).build()

    app.add_handler(
        CallbackQueryHandler(lambda u, c: handle_callback(u, c, q))
    )
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            lambda u, c: handle_title_reply(u, c, q),
        )
    )
    app.add_error_handler(_handle_bot_error)
    return app


def run_review_bot(queue: Optional[VideoQueue] = None) -> None:
    """Start long-polling for Telegram review button presses."""
    app = create_application(queue)
    log.info("Telegram review bot listening for Approve / Reject / Edit Title...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)
