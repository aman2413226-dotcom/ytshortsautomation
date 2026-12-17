"""
main.py
Entry point for Shorts Bot.

Step 1: Runs the SQLite-backed producer (fake videos up to max_stock=30) and
daily publisher loops using APScheduler, plus CLI helpers to inspect, produce,
approve, reject, and publish videos.
"""

import argparse
from datetime import datetime, timezone
import sys
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from core.config import cfg
from core.logger import get_logger, setup_logging
from core.models import VideoStatus
from core.queue import VideoQueue

setup_logging(
    log_dir=cfg.log_dir,
    level=cfg.log_level,
    max_bytes=cfg.log_max_bytes,
    backup_count=cfg.log_backup_count,
)
log = get_logger(__name__)

FAKE_GAMES = [
    ("fake-1", "Hollow Knight: Silksong"),
    ("fake-2", "Hades II"),
    ("fake-3", "GTA VI"),
    ("fake-4", "Monster Hunter Wilds"),
    ("fake-5", "Doom: The Dark Ages"),
    ("fake-6", "Civilization VII"),
    ("fake-7", "Elden Ring: Nightreign"),
    ("fake-8", "Death Stranding 2"),
]


def warn_missing_keys() -> None:
    missing = cfg.validate()
    if missing:
        log.warning(
            "API keys not yet configured in .env (%s) — OK for Step 1 fake-queue mode.",
            ", ".join(missing),
        )


def run_producer_once(queue: VideoQueue) -> bool:
    """Produce one fake video if stock < max_stock. Returns True if produced."""
    stock = queue.stock_count()
    if not queue.can_produce():
        log.info("Producer: stock full (%d/%d), skipping.", stock, queue.max_stock)
        return False

    idx = len(queue.list_videos())
    game_id, game_name = FAKE_GAMES[idx % len(FAKE_GAMES)]
    template = cfg.template_rotation[idx % len(cfg.template_rotation)]

    video_id = queue.enqueue_video(
        game_id=game_id,
        game_name=game_name,
        template=template,
        status=VideoStatus.DISCOVERED,
        title=f"[FAKE] {game_name} — {template}",
        description=f"Placeholder description for {game_name}",
        tags="Shorts,Gaming",
        source_url="https://store.steampowered.com/",
        publisher="Placeholder Publisher",
        license_note="Step 1 fake video",
    )
    for next_status in (
        VideoStatus.FETCHED,
        VideoStatus.CLIPPED,
        VideoStatus.EDITED,
        VideoStatus.AWAITING_REVIEW,
    ):
        queue.transition_status(video_id, next_status)

    log.info(
        "Producer: created fake video #%d (%s). Stock is now %d/%d.",
        video_id,
        game_name,
        queue.stock_count(),
        queue.max_stock,
    )
    return True


def run_publisher_once(queue: VideoQueue) -> bool:
    """Publish the oldest approved fake video. Returns True if one was published."""
    video = queue.next_approved_video()
    if video is None:
        log.warning(
            "Publisher: no approved videos in queue (stock=%d/%d). Would alert on Telegram.",
            queue.stock_count(),
            queue.max_stock,
        )
        return False

    now_iso = datetime.now(timezone.utc).isoformat()
    fake_yt_id = f"FAKE_YT_{video.id}"
    queue.transition_status(
        video.id,
        VideoStatus.SCHEDULED,
        publish_at=now_iso,
        youtube_id=fake_yt_id,
    )
    queue.transition_status(video.id, VideoStatus.PUBLISHED)
    log.info(
        "Publisher: published fake video #%d (%s) -> %s. Stock is now %d/%d.",
        video.id,
        video.game_name,
        fake_yt_id,
        queue.stock_count(),
        queue.max_stock,
    )
    return True


def print_status(queue: VideoQueue) -> None:
    counts = queue.counts_by_status()
    stock = queue.stock_count()
    print(f"\nStock: {stock}/{queue.max_stock} (awaiting_review + approved)")
    if counts:
        print("Counts by status:")
        for status, count in sorted(counts.items()):
            print(f"  {status:16s} {count}")
    else:
        print("Queue is empty.")

    videos = queue.list_videos()
    if videos:
        print("\nVideos (oldest first):")
        for v in videos[-15:]:
            print(f"  #{v.id:<3d} [{v.status.value:15s}] {v.game_name} ({v.template})")
    print()


def start_scheduler(queue: VideoQueue, producer_seconds: int | None = None) -> None:
    from core.hardening import cleanup_disk, default_expiry_iso, expire_stale_videos, retry_call
    from publish.publisher import acquire_publisher_lock, check_stuck_uploads, publish_next_approved
    from publish.youtube_auth import is_youtube_configured
    from review.telegram_bot import send_alert_sync, send_preview_sync

    with acquire_publisher_lock(queue.db_path.parent / "publisher.lock") as got_lock:
        if got_lock:
            check_stuck_uploads(queue)

    def hardened_producer() -> None:
        expire_stale_videos(queue)
        cleanup_disk(queue=queue)
        if not queue.can_produce():
            log.info("Producer: stock full (%d/%d), skipping.", queue.stock_count(), queue.max_stock)
            return

        from clip.crop import crop_to_vertical
        from clip.scenes import pick_cuts_for_duration
        from discover.ranker import discover_and_rank
        from edit.renderer import concat_clips, render_short
        from edit.thumbnail import generate_thumbnail
        from edit.voice import get_audio_duration, synthesize_voiceover
        from fetch.downloader import download_trailer
        from script.metadata import generate_metadata

        already_used = queue.queued_game_ids()
        games = [
            g for g in discover_and_rank(queue, skip_recent=True)
            if g.trailer_url and g.game_id not in already_used
        ]
        if not games:
            log.warning("Producer: no new eligible games with trailers found.")
            return

        game = games[0]
        idx = len(queue.list_videos())
        template = cfg.template_rotation[idx % len(cfg.template_rotation)]
        # Use weekly_releases until Step 9 adds the remaining templates
        if not (cfg.db_path.parent.parent / "edit" / "templates" / f"{template}.yaml").exists():
            template = cfg.default_template

        vid = queue.enqueue_video(
            game_id=game.game_id,
            game_name=game.name,
            template=template,
            status=VideoStatus.DISCOVERED,
            expires_at=default_expiry_iso(template),
            release_date=game.release_date,
            genres=game.genres,
        )
        try:
            raw_path, credit = retry_call(
                lambda: download_trailer(game), attempts=3, label=f"download({game.name})"
            )
            queue.transition_status(vid, VideoStatus.FETCHED)

            meta = generate_metadata(game, template_name=template, credit=credit)

            voice_path = cfg.data_dir / "clips" / f"{raw_path.stem}_voice.mp3"
            captions_path = cfg.data_dir / "clips" / f"{raw_path.stem}_captions.ass"
            retry_call(
                lambda: synthesize_voiceover(
                    meta["hook"], voice_path, captions_path=captions_path
                ),
                attempts=2,
                label=f"voice({game.name})",
            )
            target_dur = max(10.0, get_audio_duration(voice_path) + 1.0)

            segments = pick_cuts_for_duration(raw_path, target_duration=target_dur, min_cuts=5, max_cuts=7)
            part_clips = []
            for idx_seg, (start_s, end_s) in enumerate(segments):
                part_path = cfg.data_dir / "clips" / f"{raw_path.stem}_part{idx_seg}_9x16.mp4"
                crop_to_vertical(raw_path, part_path, start_s, end_s - start_s)
                part_clips.append(part_path)
            clip_path = concat_clips(part_clips, cfg.data_dir / "clips" / f"{raw_path.stem}_9x16.mp4")
            queue.transition_status(vid, VideoStatus.CLIPPED)

            output_path = cfg.data_dir / "output" / f"{raw_path.stem}_{template}.mp4"
            retry_call(
                lambda: render_short(
                    clip_path, game, output_path,
                    template_name=template,
                    voice_path=voice_path,
                    captions_path=captions_path,
                    raw_path=raw_path,
                ),
                attempts=2,
                label=f"render({game.name})",
            )
            thumb_path = output_path.with_suffix(".jpg")
            generate_thumbnail(output_path, game, thumb_path)

            for tmp_p in [*part_clips, clip_path, voice_path, captions_path]:
                if tmp_p and tmp_p.exists():
                    tmp_p.unlink(missing_ok=True)

            from core.db import db_session
            with db_session(queue.db_path) as conn:
                conn.execute(
                    """
                    UPDATE videos
                    SET title=?, description=?, tags=?, file_path=?, thumb_path=?,
                        source_url=?, publisher=?, license_note=?
                    WHERE id=?
                    """,
                    (
                        meta["title"], meta["description"], meta["tags"],
                        str(output_path), str(thumb_path),
                        credit["source_url"], credit["publisher"], credit["license_note"],
                        vid,
                    ),
                )
            queue.transition_status(vid, VideoStatus.EDITED)
            v = queue.transition_status(vid, VideoStatus.AWAITING_REVIEW)
            queue.mark_featured(game.game_id)
            send_preview_sync(v)
        except Exception as exc:
            log.error("Producer failed for %s (#%d): %s", game.name, vid, exc)
            queue.transition_status(vid, VideoStatus.FAILED, error=str(exc))
            send_alert_sync(f"❌ Producer failed for {game.name} (#{vid}): {exc}")

    def hardened_publisher() -> None:
        dry = not is_youtube_configured()
        try:
            publish_next_approved(queue, dry_run=dry)
        except Exception as exc:
            log.error("Publisher job error: %s", exc)

    tz = ZoneInfo(cfg.timezone)
    hour_str, minute_str = cfg.publish_time.split(":")

    scheduler = BlockingScheduler(timezone=tz)

    if producer_seconds is not None:
        producer_trigger = IntervalTrigger(seconds=producer_seconds, timezone=tz)
        log.info("Producer scheduled every %d seconds (test mode).", producer_seconds)
    else:
        producer_trigger = IntervalTrigger(
            hours=cfg.producer_interval_hours, timezone=tz
        )
        log.info(
            "Producer scheduled every %d hours.", cfg.producer_interval_hours
        )

    scheduler.add_job(
        hardened_producer,
        trigger=producer_trigger,
        id="producer",
        next_run_time=datetime.now(tz),
    )
    scheduler.add_job(
        hardened_publisher,
        trigger=CronTrigger(hour=int(hour_str), minute=int(minute_str), timezone=tz),
        id="publisher",
    )

    log.info(
        "Publisher scheduled daily at %s (%s). Press Ctrl+C to stop.",
        cfg.publish_time,
        cfg.timezone,
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Scheduler stopped cleanly.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Shorts Bot (Step 1 Queue CLI)")
    sub = parser.add_subparsers(dest="command")

    run_p = sub.add_parser("run", help="Start producer and publisher scheduler loops")
    run_p.add_argument(
        "--producer-seconds",
        type=int,
        default=None,
        help="Override producer interval in seconds for quick local testing",
    )

    prod_p = sub.add_parser("produce", help="Run producer once (or --fill to cap)")
    prod_p.add_argument("--fill", action="store_true", help="Fill queue up to max_stock")

    pub_p = sub.add_parser("publish", help="Publish the oldest approved video to YouTube")
    pub_p.add_argument("--dry-run", action="store_true", help="Simulate YouTube upload without calling API")

    sub.add_parser("yt-auth", help="Run one-time YouTube OAuth browser login")

    app_p = sub.add_parser("approve", help="Approve a video by ID")
    app_p.add_argument("video_id", type=int)

    rej_p = sub.add_parser("reject", help="Reject a video by ID")
    rej_p.add_argument("video_id", type=int)

    sub.add_parser("status", help="Show queue stock and video statuses")

    disc_p = sub.add_parser("discover", help="Discover and rank top trending/upcoming games")
    disc_p.add_argument("--top", type=int, default=10, help="Number of top games to print")
    disc_p.add_argument("--no-cache", action="store_true", help="Bypass API response cache")

    rank_p = sub.add_parser("rank", help="Print top 20 ranked games with score reasons (no video)")
    rank_p.add_argument("--top", type=int, default=20, help="Number of top games to print")
    rank_p.add_argument("--no-cache", action="store_true", help="Bypass API response cache")

    clip_p = sub.add_parser("clip", help="Fetch trailer and crop 9:16 clip for a ranked game")
    clip_p.add_argument("--game-id", type=str, default=None, help="Specific game_id (e.g. steam:12345)")

    rend_p = sub.add_parser("render", help="Render a complete Short MP4 for a ranked game")
    rend_p.add_argument("--game-id", type=str, default=None, help="Specific game_id (e.g. steam:12345)")
    rend_p.add_argument("--template", type=str, default="weekly_releases", help="Template name")
    rend_p.add_argument("--no-voice", action="store_true", help="Skip TTS voiceover synthesis")

    send_p = sub.add_parser("send-review", help="Send a rendered video to Telegram for approval")
    send_p.add_argument("video_id", type=int)

    sub.add_parser("review-bot", help="Start Telegram listener for Approve/Reject/Edit buttons")

    dash_p = sub.add_parser("dashboard", help="Launch FastAPI queue dashboard in the browser")
    dash_p.add_argument("--host", type=str, default="127.0.0.1")
    dash_p.add_argument("--port", type=int, default=8000)
    return parser


def main(argv: list[str] | None = None) -> int:
    warn_missing_keys()
    parser = build_parser()
    args = parser.parse_args(argv)
    queue = VideoQueue()

    cmd = args.command or "run"
    if cmd == "run":
        start_scheduler(queue, producer_seconds=getattr(args, "producer_seconds", None))
    elif cmd == "produce":
        if args.fill:
            produced = 0
            while run_producer_once(queue):
                produced += 1
            print(f"Produced {produced} fake video(s). Stock: {queue.stock_count()}/{queue.max_stock}")
        else:
            run_producer_once(queue)
    elif cmd == "publish":
        from publish.publisher import publish_next_approved
        from publish.youtube_auth import is_youtube_configured

        use_dry = args.dry_run or not is_youtube_configured()
        if not args.dry_run and use_dry:
            log.warning("YouTube client_secret.json/token.json not found — running publish in dry-run mode.")
        publish_next_approved(queue, dry_run=use_dry)
    elif cmd == "yt-auth":
        from publish.youtube_auth import get_youtube_service

        get_youtube_service()
        print("YouTube OAuth complete — token saved.")
    elif cmd == "approve":
        try:
            v = queue.approve_video(args.video_id)
            print(f"Approved video #{v.id} ({v.game_name}).")
        except (KeyError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    elif cmd == "reject":
        try:
            v = queue.reject_video(args.video_id)
            print(f"Rejected video #{v.id} ({v.game_name}). Stock: {queue.stock_count()}/{queue.max_stock}")
        except (KeyError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    elif cmd == "status":
        print_status(queue)
    elif cmd == "discover":
        from discover.ranker import discover_and_rank

        games = discover_and_rank(queue, use_cache=not args.no_cache)
        if not games:
            print("No games discovered.")
            return 0
        print(f"\nTop {min(args.top, len(games))} ranked games:")
        for i, g in enumerate(games[: args.top], start=1):
            rel = g.release_date or "TBA"
            recent_flag = " [RECENT]" if queue.was_recently_featured(g.game_id) else ""
            print(
                f"  {i:2d}. {g.name:<38s} score={g.score:.3f}  "
                f"rel={rel}  src={g.source}{recent_flag}"
            )
        print()
    elif cmd == "rank":
        from discover.ranker import discover_and_rank, score_breakdown

        games = discover_and_rank(queue, use_cache=not args.no_cache)
        if not games:
            print("No games met ranking thresholds.")
            return 0
        print(f"\nTop {min(args.top, len(games))} ranked games:")
        for i, g in enumerate(games[: args.top], start=1):
            recent = queue.was_recently_featured(g.game_id)
            _, reason = score_breakdown(g, recently_featured=recent)
            print(f"  {i:2d}. {g.name:<36s} score={g.score:.3f}  [{reason}]")
        print()
    elif cmd == "clip":
        from clip.crop import crop_to_vertical
        from clip.scenes import pick_best_segments
        from core.db import db_session
        from core.models import Game
        from discover.ranker import discover_and_rank
        from edit.renderer import concat_clips, load_template
        from fetch.downloader import download_trailer

        with db_session(queue.db_path) as conn:
            if args.game_id:
                row = conn.execute(
                    "SELECT * FROM games WHERE game_id = ?", (args.game_id,)
                ).fetchone()
            else:
                used = queue.queued_game_ids()
                rows = conn.execute(
                    "SELECT * FROM games WHERE trailer_url IS NOT NULL AND trailer_url != '' "
                    "ORDER BY score DESC"
                ).fetchall()
                row = next(
                    (
                        r for r in rows
                        if r["game_id"] not in used and not queue.was_recently_featured(r["game_id"])
                    ),
                    None,
                )

        if row is None:
            used = queue.queued_game_ids()
            games = [
                g for g in discover_and_rank(queue, skip_recent=True)
                if g.trailer_url and g.game_id not in used
            ]
            if not games:
                print("No ranked game with a trailer URL found.", file=sys.stderr)
                return 1
            game = games[0]
        else:
            game = Game(
                game_id=row["game_id"],
                name=row["name"],
                release_date=row["release_date"],
                popularity=row["popularity"],
                source=row["source"],
                trailer_url=row["trailer_url"],
                trailer_name=row["trailer_name"] if "trailer_name" in row.keys() else None,
                publisher=row["publisher"],
                price=row["price"],
                platforms=row["platforms"],
                summary=row["summary"] if "summary" in row.keys() else None,
                genres=row["genres"] if "genres" in row.keys() else None,
                themes=row["themes"] if "themes" in row.keys() else None,
                score=row["score"],
            )

        raw_path, credit = download_trailer(game)
        clip_count = int(load_template(cfg.default_template).get("clip_count", 1))
        segments = pick_best_segments(raw_path, top_k=clip_count)
        part_clips = []
        for idx_seg, (start_s, end_s) in enumerate(segments):
            part_path = cfg.data_dir / "clips" / f"{raw_path.stem}_part{idx_seg}_9x16.mp4"
            crop_to_vertical(raw_path, part_path, start_s, end_s - start_s)
            part_clips.append(part_path)
        clip_path = concat_clips(part_clips, cfg.data_dir / "clips" / f"{raw_path.stem}_9x16.mp4")

        vid = queue.enqueue_video(
            game_id=game.game_id,
            game_name=game.name,
            template=cfg.default_template,
            status=VideoStatus.DISCOVERED,
            file_path=str(clip_path),
            source_url=credit["source_url"],
            publisher=credit["publisher"],
            license_note=credit["license_note"],
        )
        queue.transition_status(vid, VideoStatus.FETCHED)
        queue.transition_status(vid, VideoStatus.CLIPPED)
        print(f"Clipped video #{vid} ({game.name}) -> {clip_path}")
    elif cmd == "render":
        from clip.crop import crop_to_vertical
        from clip.scenes import pick_cuts_for_duration
        from core.db import db_session
        from core.models import Game
        from discover.ranker import discover_and_rank
        from edit.renderer import concat_clips, render_short
        from edit.thumbnail import generate_thumbnail
        from edit.voice import get_audio_duration, synthesize_voiceover
        from fetch.downloader import download_trailer
        from script.metadata import generate_metadata

        with db_session(queue.db_path) as conn:
            if args.game_id:
                row = conn.execute(
                    "SELECT * FROM games WHERE game_id = ?", (args.game_id,)
                ).fetchone()
            else:
                used = queue.queued_game_ids()
                rows = conn.execute(
                    "SELECT * FROM games WHERE trailer_url IS NOT NULL AND trailer_url != '' "
                    "ORDER BY score DESC"
                ).fetchall()
                row = next(
                    (
                        r for r in rows
                        if r["game_id"] not in used and not queue.was_recently_featured(r["game_id"])
                    ),
                    None,
                )

        if row is None:
            used = queue.queued_game_ids()
            games = [
                g for g in discover_and_rank(queue, skip_recent=True)
                if g.trailer_url and g.game_id not in used
            ]
            if not games:
                print("No ranked game with a trailer URL found.", file=sys.stderr)
                return 1
            game = games[0]
        else:
            game = Game(
                game_id=row["game_id"],
                name=row["name"],
                release_date=row["release_date"],
                popularity=row["popularity"],
                source=row["source"],
                trailer_url=row["trailer_url"],
                trailer_name=row["trailer_name"] if "trailer_name" in row.keys() else None,
                publisher=row["publisher"],
                price=row["price"],
                platforms=row["platforms"],
                summary=row["summary"] if "summary" in row.keys() else None,
                genres=row["genres"] if "genres" in row.keys() else None,
                themes=row["themes"] if "themes" in row.keys() else None,
                score=row["score"],
            )

        raw_path, credit = download_trailer(game)
        meta = generate_metadata(game, template_name=args.template, credit=credit)

        voice_path = None
        captions_path = None
        target_dur = 14.0
        if not args.no_voice:
            voice_path = cfg.data_dir / "clips" / f"{raw_path.stem}_voice.mp3"
            captions_path = cfg.data_dir / "clips" / f"{raw_path.stem}_captions.ass"
            synthesize_voiceover(meta["hook"], voice_path, captions_path=captions_path)
            target_dur = max(10.0, get_audio_duration(voice_path) + 1.0)

        segments = pick_cuts_for_duration(raw_path, target_duration=target_dur, min_cuts=5, max_cuts=7)
        part_clips = []
        for idx_seg, (start_s, end_s) in enumerate(segments):
            part_path = cfg.data_dir / "clips" / f"{raw_path.stem}_part{idx_seg}_9x16.mp4"
            crop_to_vertical(raw_path, part_path, start_s, end_s - start_s)
            part_clips.append(part_path)
        clip_path = concat_clips(part_clips, cfg.data_dir / "clips" / f"{raw_path.stem}_9x16.mp4")

        output_path = cfg.data_dir / "output" / f"{raw_path.stem}_{args.template}.mp4"
        render_short(
            clip_path,
            game,
            output_path,
            template_name=args.template,
            voice_path=voice_path,
            captions_path=captions_path,
            raw_path=raw_path,
        )

        thumb_path = output_path.with_suffix(".jpg")
        generate_thumbnail(output_path, game, thumb_path)

        for tmp_p in [*part_clips, clip_path, voice_path, captions_path]:
            if tmp_p and tmp_p.exists():
                tmp_p.unlink(missing_ok=True)

        vid = queue.enqueue_video(
            game_id=game.game_id,
            game_name=game.name,
            template=args.template,
            status=VideoStatus.DISCOVERED,
            title=meta["title"],
            description=meta["description"],
            tags=meta["tags"],
            file_path=str(output_path),
            thumb_path=str(thumb_path),
            source_url=credit["source_url"],
            publisher=credit["publisher"],
            license_note=credit["license_note"],
            release_date=game.release_date,
            genres=game.genres,
        )
        for st in (VideoStatus.FETCHED, VideoStatus.CLIPPED, VideoStatus.EDITED):
            queue.transition_status(vid, st)
        queue.mark_featured(game.game_id)
        print(f"Rendered Short #{vid} ({meta['title']}) -> {output_path}")
        print(f"Thumbnail -> {thumb_path}")
    elif cmd == "send-review":
        from review.telegram_bot import send_preview_sync

        v = queue.get_video(args.video_id)
        if v is None:
            print(f"Error: Video #{args.video_id} not found.", file=sys.stderr)
            return 1
        if v.status == VideoStatus.EDITED:
            v = queue.transition_status(v.id, VideoStatus.AWAITING_REVIEW)
        sent = send_preview_sync(v)
        print("Sent to Telegram." if sent else "Telegram not configured — skipped sending.")
    elif cmd == "review-bot":
        from review.telegram_bot import run_review_bot

        run_review_bot(queue)
    elif cmd == "dashboard":
        import uvicorn
        from dashboard.app import create_app

        uvicorn.run(create_app(queue.db_path), host=args.host, port=args.port)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
