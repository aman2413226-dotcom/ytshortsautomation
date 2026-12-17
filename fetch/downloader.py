"""
fetch/downloader.py
Downloads game trailers from whitelisted sources into data/raw/.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urljoin, urlparse
import certifi
import requests

from core.config import cfg
from core.logger import get_logger
from core.models import Game
from fetch.sources import build_credit_record, is_allowed_source, save_source_sidecar

log = get_logger(__name__)


def _safe_filename(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", text).strip("_") or "trailer"


def _is_youtube_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("youtube.com") or host == "youtu.be"


def _download_hls(url: str, out_path: Path, timeout: int = 120) -> None:
    """Download an HLS (.m3u8) stream via requests and remux locally with FFmpeg."""
    headers = {"User-Agent": "ShortsBot/1.0"}
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    playlist_text = resp.text
    base_url = resp.url

    # If master playlist, pick the last (usually highest-bandwidth) variant stream
    if "#EXT-X-STREAM-INF" in playlist_text:
        variants = [
            line.strip()
            for line in playlist_text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if not variants:
            raise RuntimeError(f"Empty HLS master playlist: {url}")
        variant_url = urljoin(base_url, variants[-1])
        resp = requests.get(variant_url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        playlist_text = resp.text
        base_url = resp.url

    with tempfile.TemporaryDirectory(dir=out_path.parent) as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        local_lines: list[str] = []
        seg_idx = 0

        for raw_line in playlist_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#EXT-X-MAP:"):
                m = re.search(r'URI="([^"]+)"', line)
                if m:
                    init_url = urljoin(base_url, m.group(1))
                    init_file = tmp_dir / "init.mp4"
                    init_file.write_bytes(
                        requests.get(init_url, headers=headers, timeout=timeout).content
                    )
                    line = re.sub(r'URI="([^"]+)"', f'URI="{init_file.name}"', line)
                local_lines.append(line)
            elif line.startswith("#"):
                local_lines.append(line)
            else:
                seg_url = urljoin(base_url, line)
                seg_ext = Path(urlparse(seg_url).path).suffix or ".ts"
                seg_file = tmp_dir / f"seg_{seg_idx:05d}{seg_ext}"
                seg_idx += 1
                r = requests.get(seg_url, headers=headers, timeout=timeout)
                r.raise_for_status()
                seg_file.write_bytes(r.content)
                local_lines.append(seg_file.name)

        local_m3u8 = tmp_dir / "local.m3u8"
        local_m3u8.write_text("\n".join(local_lines) + "\n", encoding="utf-8")

        cmd = [
            "ffmpeg",
            "-y",
            "-allowed_extensions", "ALL",
            "-i", str(local_m3u8),
            "-c", "copy",
            str(out_path),
        ]
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
            raise RuntimeError(
                f"FFmpeg local HLS remux failed for {url}: {res.stderr[-500:].strip()}"
            )


def download_trailer(
    game: Game,
    out_dir: Path | None = None,
    timeout: int = 120,
) -> tuple[Path, dict[str, str]]:
    """
    Download the trailer for `game` from `game.trailer_url`.
    Returns `(downloaded_file_path, credit_record)`.
    Raises ValueError if no URL or URL is not whitelisted.
    """
    url = (game.trailer_url or "").strip()
    if not url:
        raise ValueError(f"Game '{game.name}' ({game.game_id}) has no trailer_url.")
    if not is_allowed_source(url):
        raise ValueError(f"Source URL is not in the allowed domain whitelist: {url}")

    target_dir = out_dir or (cfg.data_dir / "raw")
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename(game.game_id)
    credit = build_credit_record(game, url)

    if _is_youtube_url(url):
        out_path = target_dir / f"{stem}.mp4"
        cmd = [
            sys.executable, "-m", "yt_dlp",
            "-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "--merge-output-format", "mp4",
        ]
        node_bin = shutil.which("node")
        if node_bin:
            cmd.extend(["--js-runtimes", f"node:{node_bin}"])
        cmd.extend(["-o", str(out_path), url])
        log.info("Downloading trailer via yt-dlp: %s", url)
        env = {**os.environ, "SSL_CERT_FILE": certifi.where()}
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0 or not out_path.exists():
            raise RuntimeError(f"yt-dlp failed for {url}: {res.stderr.strip()}")
        save_source_sidecar(out_path, credit)
        return out_path, credit

    if urlparse(url).path.lower().endswith(".m3u8"):
        out_path = target_dir / f"{stem}.mp4"
        log.info("Downloading HLS trailer for %s -> %s", game.name, out_path.name)
        _download_hls(url, out_path, timeout=timeout)
        save_source_sidecar(out_path, credit)
        return out_path, credit

    # Direct HTTP media stream (e.g., Steam .mp4 / .webm)
    path_ext = Path(urlparse(url).path).suffix.lower()
    ext = path_ext if path_ext in (".mp4", ".webm", ".mov", ".mkv") else ".mp4"
    out_path = target_dir / f"{stem}{ext}"

    log.info("Downloading trailer for %s -> %s", game.name, out_path.name)
    with requests.get(
        url,
        stream=True,
        headers={"User-Agent": "ShortsBot/1.0"},
        timeout=timeout,
    ) as resp:
        resp.raise_for_status()
        with open(out_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 64):
                if chunk:
                    f.write(chunk)

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError(f"Downloaded file is empty: {out_path}")

    save_source_sidecar(out_path, credit)
    log.info("Saved trailer (%d bytes) + credit sidecar.", out_path.stat().st_size)
    return out_path, credit
