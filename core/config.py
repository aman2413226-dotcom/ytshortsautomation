"""
core/config.py
Loads .env and config.yaml once; exposes a single `cfg` object used everywhere.
"""

import os
from pathlib import Path
import yaml
from dotenv import load_dotenv

# ── Locate project root (the folder containing this package) ─────────────────
ROOT = Path(__file__).resolve().parent.parent

# Load .env from project root (silently skips if file not found)
load_dotenv(ROOT / ".env")


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


class Config:
    """
    Single source of truth for all settings.
    YAML values are defaults; .env variables always override paths/keys.
    """

    def __init__(self):
        self._yaml = _load_yaml(ROOT / "config.yaml")

        # ── Env / API keys ───────────────────────────────────────────────────
        self.igdb_client_id: str = os.environ.get("IGDB_CLIENT_ID", "")
        self.igdb_client_secret: str = os.environ.get("IGDB_CLIENT_SECRET", "")

        self.telegram_bot_token: str = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self.telegram_chat_id: str = os.environ.get("TELEGRAM_CHAT_ID", "")

        self.youtube_client_secret_file: Path = ROOT / os.environ.get(
            "YOUTUBE_CLIENT_SECRET_FILE", "client_secret.json"
        )
        self.youtube_token_file: Path = ROOT / os.environ.get(
            "YOUTUBE_TOKEN_FILE", "token.json"
        )

        self.reddit_client_id: str = os.environ.get("REDDIT_CLIENT_ID", "")
        self.reddit_client_secret: str = os.environ.get("REDDIT_CLIENT_SECRET", "")
        self.reddit_user_agent: str = os.environ.get(
            "REDDIT_USER_AGENT", "ShortsBot/1.0"
        )

        # ── Groq (cloud LLM) ──────────────────────────────────────────────────
        self.groq_api_key: str = os.environ.get("GROQ_API_KEY", "")
        self.groq_model: str = os.environ.get(
            "GROQ_MODEL", self._y("groq", "model", "openai/gpt-oss-20b")
        )

        # ── Paths ────────────────────────────────────────────────────────────
        self.data_dir: Path = ROOT / os.environ.get("DATA_DIR", "data")
        self.assets_dir: Path = ROOT / os.environ.get("ASSETS_DIR", "assets")
        self.log_dir: Path = ROOT / os.environ.get("LOG_DIR", "data/logs")
        self.db_path: Path = ROOT / os.environ.get("DB_PATH", "data/db.sqlite")

        # Ensure runtime directories exist
        for d in (self.data_dir, self.log_dir,
                  self.data_dir / "raw", self.data_dir / "clips",
                  self.data_dir / "output"):
            d.mkdir(parents=True, exist_ok=True)

        # ── Queue ─────────────────────────────────────────────────────────────
        self.max_stock: int = self._y("queue", "max_stock", 30)
        self.producer_interval_hours: int = self._y(
            "queue", "producer_interval_hours", 4
        )
        self.expiry_days: int = self._y("queue", "expiry_days", 7)

        # ── Publisher ─────────────────────────────────────────────────────────
        self.audience: str = self._y("publisher", "audience", "india")
        default_slots = {
            "india": {
                "timezone": "Asia/Kolkata",
                "days": [0, 1, 2, 3, 4, 5, 6],
                "time": "19:00",
            },
            "us": {
                "timezone": "America/New_York",
                "days": [4, 5, 6],
                "time": "16:00",
            },
        }
        self.publisher_slots: dict = self._y("publisher", "slots", default_slots)
        active_slot = self.publisher_slots.get(self.audience, {})
        self.publish_time: str = active_slot.get(
            "time", self._y("publisher", "publish_time", "19:00")
        )
        self.timezone: str = active_slot.get(
            "timezone", self._y("publisher", "timezone", "Asia/Kolkata")
        )

        # ── Ranking ───────────────────────────────────────────────────────────
        self.novelty_window_days: int = self._y("ranking", "novelty_window_days", 14)
        self.max_games_per_run: int = self._y("ranking", "max_games_per_run", 1)
        self.min_score_threshold: float = self._y(
            "ranking", "min_score_threshold", 0.1
        )
        self.min_popularity: float = float(self._y("ranking", "min_popularity", 0.4))
        self.publisher_bonus: float = float(self._y("ranking", "publisher_bonus", 0.12))
        self.priority_publishers: list[str] = list(
            self._y("ranking", "priority_publishers", []) or []
        )

        # ── Video ─────────────────────────────────────────────────────────────
        self.clip_duration_min: int = self._y("video", "clip_duration_min", 5)
        self.clip_duration_max: int = self._y("video", "clip_duration_max", 8)
        self.resolution: tuple[int, int] = (
            self._y("video", "resolution_width", 1080),
            self._y("video", "resolution_height", 1920),
        )
        self.fps: int = self._y("video", "fps", 30)
        self.bitrate: str = self._y("video", "bitrate", "8M")

        # ── Voice ─────────────────────────────────────────────────────────────
        self.voice_engine: str = self._y("voice", "engine", "edge-tts")
        self.edge_tts_voice: str = self._y(
            "voice", "edge_tts_voice", "en-US-AndrewMultilingualNeural"
        )
        self.voice_rate: str = self._y("voice", "voice_rate", "+3%")
        self.voice_pitch: str = self._y("voice", "voice_pitch", "+0Hz")
        self.sentence_pause_sec: float = float(
            self._y("voice", "sentence_pause_sec", 0.3)
        )
        self.piper_model: str = self._y("voice", "piper_model", "en_US-lessac-medium")
        self.voice_speed: float = self._y("voice", "speed", 1.0)

        # ── Music ─────────────────────────────────────────────────────────────
        self.music_enabled: bool = self._y("music", "enabled", True)
        self.music_volume: float = self._y("music", "volume", 0.15)

        # ── Captions ──────────────────────────────────────────────────────────
        self.captions_enabled: bool = self._y("captions", "enabled", False)
        self.captions_model: str = self._y("captions", "model", "tiny")

        # ── Groq (script generation) ──────────────────────────────────────────
        self.groq_timeout: int = self._y("groq", "timeout", 30)
        self.groq_temperature: float = self._y("groq", "temperature", 0.7)
        self.groq_max_tokens: int = self._y("groq", "max_tokens", 1024)
        self.num_title_options: int = self._y("groq", "num_title_options", 3)

        # ── YouTube ───────────────────────────────────────────────────────────
        self.yt_category_id: str = self._y("youtube", "category_id", "20")
        self.yt_language: str = self._y("youtube", "default_language", "en")
        self.yt_made_for_kids: bool = self._y("youtube", "made_for_kids", False)
        self.yt_privacy_status: str = self._y("youtube", "privacy_status", "private")

        # ── Templates ─────────────────────────────────────────────────────────
        self.default_template: str = self._y("templates", "default", "weekly_releases")
        self.template_rotation: list[str] = self._y(
            "templates", "rotation", ["weekly_releases"]
        )

        # ── Logging ───────────────────────────────────────────────────────────
        self.log_level: str = self._y("logging", "level", "INFO")
        self.log_max_bytes: int = self._y("logging", "max_bytes", 5_242_880)
        self.log_backup_count: int = self._y("logging", "backup_count", 3)

    # ── Helper ───────────────────────────────────────────────────────────────
    def _y(self, section: str, key: str, default=None):
        """Safely read a two-level YAML key."""
        sec = self._yaml.get(section)
        if not isinstance(sec, dict):
            return default
        val = sec.get(key, default)
        return val if val is not None else default

    def validate(self) -> list[str]:
        """Return a list of missing required settings (empty = all good)."""
        missing = []
        required = {
            "IGDB_CLIENT_ID": self.igdb_client_id,
            "IGDB_CLIENT_SECRET": self.igdb_client_secret,
            "TELEGRAM_BOT_TOKEN": self.telegram_bot_token,
            "TELEGRAM_CHAT_ID": self.telegram_chat_id,
            "GROQ_API_KEY": self.groq_api_key,
        }
        for name, val in required.items():
            if not val:
                missing.append(name)
        return missing


# ── Singleton ─────────────────────────────────────────────────────────────────
cfg = Config()
