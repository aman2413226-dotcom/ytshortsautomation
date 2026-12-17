"""
core/logger.py
Centralised logging setup.  Import `get_logger` in every module.

Usage:
    from core.logger import get_logger
    log = get_logger(__name__)
    log.info("Hello")
"""

import logging
import logging.handlers
from pathlib import Path


def setup_logging(
    log_dir: Path,
    level: str = "INFO",
    max_bytes: int = 5_242_880,
    backup_count: int = 3,
) -> None:
    """
    Call once at startup (main.py).  Sets up:
      - Rotating file handler  → data/logs/shorts_bot.log
      - Console (stream) handler with the same level
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "shorts_bot.log"

    numeric_level = getattr(logging, level.upper(), logging.INFO)

    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Rotating file handler
    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    file_handler.setLevel(numeric_level)

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(fmt)
    console_handler.setLevel(numeric_level)

    # Root logger
    root = logging.getLogger()
    root.setLevel(numeric_level)

    # Avoid adding duplicate handlers on reload
    if not root.handlers:
        root.addHandler(file_handler)
        root.addHandler(console_handler)

    # Prevent httpx from logging full Telegram Bot API URLs (which contain the bot token)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Return a named logger.  Call setup_logging() first."""
    return logging.getLogger(name)
