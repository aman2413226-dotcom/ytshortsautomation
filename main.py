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
        run_producer_once,
        trigger=producer_trigger,
        args=[queue],
        id="producer",
        next_run_time=datetime.now(tz),
    )
    scheduler.add_job(
        run_publisher_once,
        trigger=CronTrigger(hour=int(hour_str), minute=int(minute_str), timezone=tz),
        args=[queue],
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

    sub.add_parser("publish", help="Publish the oldest approved video once")

    app_p = sub.add_parser("approve", help="Approve a video by ID")
    app_p.add_argument("video_id", type=int)

    rej_p = sub.add_parser("reject", help="Reject a video by ID")
    rej_p.add_argument("video_id", type=int)

    sub.add_parser("status", help="Show queue stock and video statuses")

    disc_p = sub.add_parser("discover", help="Discover and rank top trending/upcoming games")
    disc_p.add_argument("--top", type=int, default=10, help="Number of top games to print")
    disc_p.add_argument("--no-cache", action="store_true", help="Bypass API response cache")

    clip_p = sub.add_parser("clip", help="Fetch trailer and crop 9:16 clip for a ranked game")
    clip_p.add_argument("--game-id", type=str, default=None, help="Specific game_id (e.g. steam:12345)")

    rend_p = sub.add_parser("render", help="Render a complete Short MP4 for a ranked game")
    rend_p.add_argument("--game-id", type=str, default=None, help="Specific game_id (e.g. steam:12345)")
    rend_p.add_argument("--template", type=str, default="weekly_releases", help="Template name")
    rend_p.add_argument("--no-voice", action="store_true", help="Skip TTS voiceover synthesis")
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
        run_publisher_once(queue)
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
    elif cmd == "clip":
        from clip.crop import crop_to_vertical
        from clip.scenes import pick_best_segments
        from core.db import db_session
        from core.models import Game
        from discover.ranker import discover_and_rank
        from fetch.downloader import download_trailer

        with db_session(queue.db_path) as conn:
            if args.game_id:
                row = conn.execute(
                    "SELECT * FROM games WHERE game_id = ?", (args.game_id,)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM games WHERE trailer_url IS NOT NULL AND trailer_url != '' "
                    "ORDER BY score DESC LIMIT 1"
                ).fetchone()

        if row is None:
            games = [g for g in discover_and_rank(queue) if g.trailer_url]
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
                publisher=row["publisher"],
                price=row["price"],
                platforms=row["platforms"],
                score=row["score"],
            )

        raw_path, credit = download_trailer(game)
        segments = pick_best_segments(raw_path, top_k=1)
        start_s, end_s = segments[0]
        clip_path = cfg.data_dir / "clips" / f"{raw_path.stem}_9x16.mp4"
        crop_to_vertical(raw_path, clip_path, start_s, end_s - start_s)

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
        from clip.scenes import pick_best_segments
        from core.db import db_session
        from core.models import Game
        from discover.ranker import discover_and_rank
        from edit.renderer import render_short
        from edit.thumbnail import generate_thumbnail
        from edit.voice import synthesize_voiceover
        from fetch.downloader import download_trailer
        from script.metadata import generate_metadata

        with db_session(queue.db_path) as conn:
            if args.game_id:
                row = conn.execute(
                    "SELECT * FROM games WHERE game_id = ?", (args.game_id,)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM games WHERE trailer_url IS NOT NULL AND trailer_url != '' "
                    "ORDER BY score DESC LIMIT 1"
                ).fetchone()

        if row is None:
            games = [g for g in discover_and_rank(queue) if g.trailer_url]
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
                publisher=row["publisher"],
                price=row["price"],
                platforms=row["platforms"],
                score=row["score"],
            )

        raw_path, credit = download_trailer(game)
        meta = generate_metadata(game, template_name=args.template, credit=credit)

        segments = pick_best_segments(raw_path, top_k=1)
        start_s, end_s = segments[0]
        clip_path = cfg.data_dir / "clips" / f"{raw_path.stem}_9x16.mp4"
        crop_to_vertical(raw_path, clip_path, start_s, end_s - start_s)

        voice_path = None
        if not args.no_voice:
            voice_path = cfg.data_dir / "clips" / f"{raw_path.stem}_voice.mp3"
            synthesize_voiceover(meta["hook"], voice_path)

        output_path = cfg.data_dir / "output" / f"{raw_path.stem}_{args.template}.mp4"
        render_short(
            clip_path,
            game,
            output_path,
            template_name=args.template,
            voice_path=voice_path,
            raw_path=raw_path,
        )

        thumb_path = output_path.with_suffix(".jpg")
        generate_thumbnail(output_path, game, thumb_path)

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
        )
        for st in (VideoStatus.FETCHED, VideoStatus.CLIPPED, VideoStatus.EDITED):
            queue.transition_status(vid, st)
        print(f"Rendered Short #{vid} ({meta['title']}) -> {output_path}")
        print(f"Thumbnail -> {thumb_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
