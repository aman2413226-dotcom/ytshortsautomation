"""
discover/__init__.py
Shared JSON file cache helpers for discovery API clients.
"""

import json
import time
from pathlib import Path
from typing import Any, Optional

from core.config import cfg
from core.logger import get_logger

log = get_logger(__name__)


def _cache_path(key: str) -> Path:
    cache_dir = cfg.data_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_key = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in key)
    return cache_dir / f"{safe_key}.json"


def read_cache(key: str, ttl_hours: float = 6.0) -> Optional[Any]:
    """Return cached JSON data if it exists and is newer than ttl_hours."""
    path = _cache_path(key)
    if not path.exists():
        return None
    age_seconds = time.time() - path.stat().st_mtime
    if age_seconds > ttl_hours * 3600:
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        log.debug("Cache read failed for %s: %s", key, exc)
        return None


def write_cache(key: str, data: Any) -> None:
    """Persist JSON-serializable data to the discovery cache."""
    path = _cache_path(key)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError as exc:
        log.warning("Cache write failed for %s: %s", key, exc)
