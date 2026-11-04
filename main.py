"""
main.py
Entry point for Shorts Bot.
Initialises logging, validates config, then starts the APScheduler loops.

Step 0: boots up and prints a config health-check.
        Producer and Publisher loops are stubbed — filled in Step 1+.
"""

import sys
from core.config import cfg
from core.logger import setup_logging, get_logger

# ── Boot logging ─────────────────────────────────────────────────────────────
setup_logging(
    log_dir=cfg.log_dir,
    level=cfg.log_level,
    max_bytes=cfg.log_max_bytes,
    backup_count=cfg.log_backup_count,
)
log = get_logger(__name__)


def check_config() -> bool:
    missing = cfg.validate()
    if missing:
        log.warning("Missing required env vars: %s", ", ".join(missing))
        log.warning("Copy .env.example → .env and fill in the values.")
        return False
    log.info("Config OK — all required env vars are set.")
    return True


def main():
    log.info("=" * 60)
    log.info("Shorts Bot starting up")
    log.info("=" * 60)

    config_ok = check_config()
    if not config_ok:
        log.error("Fix your .env before continuing. Exiting.")
        sys.exit(1)

    log.info("DB path      : %s", cfg.db_path)
    log.info("Queue cap    : %s", cfg.max_stock)
    log.info("Publish time : %s %s", cfg.publish_time, cfg.timezone)
    log.info("Groq model   : %s", cfg.groq_model)
    log.info("Voice engine : %s", cfg.voice_engine)

    # ── Scheduler (stubbed — filled in Step 1) ───────────────────────────────
    log.info("Scheduler not yet configured (Step 1). Exiting cleanly.")


if __name__ == "__main__":
    main()
