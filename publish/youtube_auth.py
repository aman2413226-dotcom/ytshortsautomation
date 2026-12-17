"""
publish/youtube_auth.py
One-time OAuth 2.0 login for YouTube Data API v3, storing and refreshing token.json.
"""

from pathlib import Path
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from core.config import cfg
from core.logger import get_logger

log = get_logger(__name__)

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def is_youtube_configured() -> bool:
    """Return True if client_secret.json or an existing token.json is present."""
    return cfg.youtube_client_secret_file.exists() or cfg.youtube_token_file.exists()


def get_youtube_service(
    client_secret_file: Optional[Path] = None,
    token_file: Optional[Path] = None,
):
    """
    Return an authenticated YouTube Data API v3 client.
    Runs the local browser OAuth flow on first use and saves token.json.
    """
    secret_path = Path(client_secret_file or cfg.youtube_client_secret_file)
    token_path = Path(token_file or cfg.youtube_token_file)

    creds: Optional[Credentials] = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            log.info("Refreshing expired YouTube OAuth token...")
            creds.refresh(Request())
        else:
            if not secret_path.exists():
                raise FileNotFoundError(
                    f"YouTube OAuth client_secret.json not found at {secret_path}. "
                    "Download it from Google Cloud Console (see API_KEYS_GUIDE.md)."
                )
            log.info("Starting YouTube OAuth browser login...")
            flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
            creds = flow.run_local_server(port=0)

        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
        log.info("Saved YouTube OAuth token to %s", token_path)

    return build("youtube", "v3", credentials=creds)
