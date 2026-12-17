"""
edit/thumbnail.py
Simple Pillow thumbnail generator from a rendered Short video frame.
"""

from pathlib import Path
import textwrap
import cv2
from PIL import Image, ImageDraw

from core.logger import get_logger
from core.models import Game
from edit.renderer import _load_font

log = get_logger(__name__)


def generate_thumbnail(
    video_path: Path,
    game: Game,
    output_path: Path,
) -> Path:
    """
    Extract a middle frame from `video_path`, overlay a clean title banner,
    and save as a JPEG thumbnail at `output_path`.
    """
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video for thumbnail: {video_path}")

    try:
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        target_frame = max(0, frame_count // 2)
        cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        if not ok or frame is None:
            raise RuntimeError(f"Could not read frame from {video_path}")
    finally:
        cap.release()

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb).convert("RGBA")
    w, h = img.size

    # Darken center/bottom strip for readable thumbnail title
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    band_top = int(h * 0.62)
    band_bottom = int(h * 0.88)
    draw.rectangle([0, band_top, w, band_bottom], fill=(10, 15, 30, 195))

    font = _load_font(76, bold=True)
    lines = textwrap.wrap(game.name, width=18)[:2]
    y = band_top + 45
    for line in lines:
        bb = draw.textbbox((0, 0), line, font=font)
        lw = bb[2] - bb[0]
        draw.text(((w - lw) // 2, y), line, font=font, fill=(255, 255, 255, 255))
        y += 90

    composed = Image.alpha_composite(img, overlay).convert("RGB")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    composed.save(output_path, format="JPEG", quality=90)
    log.info("Generated thumbnail -> %s", output_path.name)
    return output_path
