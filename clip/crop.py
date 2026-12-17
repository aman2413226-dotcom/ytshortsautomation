"""
clip/crop.py
Extracts a segment and reframes it to 9:16 (1080x1920) vertical MP4 using FFmpeg.
"""

from pathlib import Path
import subprocess

from core.config import cfg
from core.logger import get_logger

log = get_logger(__name__)


def crop_to_vertical(
    input_path: Path,
    output_path: Path,
    start_sec: float,
    duration_sec: float,
    width: int | None = None,
    height: int | None = None,
    fps: int | None = None,
) -> Path:
    """
    Cut `[start_sec, start_sec + duration_sec]` from `input_path` and center-crop
    it to vertical 9:16 (`width` x `height`) MP4 at `output_path`.
    """
    w = width or cfg.resolution[0]
    h = height or cfg.resolution[1]
    target_fps = fps or cfg.fps

    output_path.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},"
        f"fps={target_fps},"
        "setsar=1"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-ss", f"{start_sec:.3f}",
        "-i", str(input_path),
        "-t", f"{duration_sec:.3f}",
        "-map", "0:v:0",
        "-map", "0:a:0?",
        "-vf", vf,
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(output_path),
    ]

    log.info(
        "Cropping %s [%.2fs + %.2fs] -> %s (%dx%d)",
        input_path.name,
        start_sec,
        duration_sec,
        output_path.name,
        w,
        h,
    )
    res = subprocess.run(
        cmd, capture_output=True, text=True, timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(
            f"FFmpeg crop failed for {input_path.name}: {res.stderr[-500:].strip()}"
        )

    return output_path
