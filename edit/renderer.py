"""
edit/renderer.py
Builds the final 1080x1920 Short MP4 from a 9:16 clip, template YAML,
Pillow text overlays, voiceover audio, and optional background music bed.
"""

from datetime import date, datetime, timezone
from pathlib import Path
import subprocess
import textwrap
from typing import Optional

from PIL import Image, ImageDraw, ImageFont
import yaml

from clip.scenes import get_video_duration
from core.config import ROOT, cfg
from core.logger import get_logger
from core.models import Game

log = get_logger(__name__)

TEMPLATES_DIR = ROOT / "edit" / "templates"


def load_template(template_name: str = "weekly_releases") -> dict:
    """Load a YAML template configuration from edit/templates/."""
    path = TEMPLATES_DIR / f"{template_name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Template not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a clean TrueType font from assets/fonts or Windows Fonts."""
    custom_fonts = list((cfg.assets_dir / "fonts").glob("*.ttf"))
    candidates: list[Path] = list(custom_fonts)
    if bold:
        candidates.extend([
            Path(r"C:\Windows\Fonts\segoeuib.ttf"),
            Path(r"C:\Windows\Fonts\arialbd.ttf"),
        ])
    else:
        candidates.extend([
            Path(r"C:\Windows\Fonts\segoeui.ttf"),
            Path(r"C:\Windows\Fonts\arial.ttf"),
        ])

    for font_path in candidates:
        if font_path.exists():
            try:
                return ImageFont.truetype(str(font_path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _format_short_date(date_str: Optional[str]) -> Optional[str]:
    """Format '2026-12-14' as 'Dec 14'."""
    if not date_str:
        return None
    try:
        dt = date.fromisoformat(date_str[:10])
        return f"{dt.strftime('%b')} {dt.day}"
    except ValueError:
        return date_str


def _resolve_badge_text(
    game: Game,
    template: dict,
    *,
    today: Optional[date] = None,
) -> str:
    """Return 'OUT NOW' if released at render time, otherwise 'OUT <Mon D>'."""
    default_badge = str(template.get("badge_text", "FEATURED GAME")).upper()
    if game.release_date:
        try:
            rel = date.fromisoformat(game.release_date[:10])
            ref = today or datetime.now(timezone.utc).date()
            if rel <= ref:
                return "OUT NOW"
            short = _format_short_date(game.release_date)
            if short:
                return f"OUT {short.upper()}"
        except ValueError:
            pass
    return default_badge


def build_overlay_image(game: Game, template: dict, output_png: Path) -> Path:
    """Render a transparent 1080x1920 RGBA overlay with badge, title, and metadata."""
    layout = template.get("layout", {})
    style = template.get("style", {})

    w = int(layout.get("width", 1080))
    h = int(layout.get("height", 1920))
    margin_x = int(layout.get("safe_margin_x", 72))
    badge_y = int(layout.get("badge_y", 140))
    title_y = int(layout.get("title_y", 230))
    info_y = int(layout.get("info_y", 1540))

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    badge_font = _load_font(int(style.get("badge_font_size", 40)), bold=True)
    title_font = _load_font(int(style.get("title_font_size", 68)), bold=True)
    meta_font = _load_font(int(style.get("meta_font_size", 42)), bold=False)

    # 1. Top badge pill (centered with exact textbbox offset)
    badge_text = _resolve_badge_text(game, template)
    bb = draw.textbbox((0, 0), badge_text, font=badge_font)
    bw, bh = bb[2] - bb[0], bb[3] - bb[1]
    pad_x, pad_y = 32, 16
    bx1 = (w - (bw + pad_x * 2)) // 2
    bx2 = bx1 + bw + pad_x * 2
    by2 = badge_y + bh + pad_y * 2
    draw.rounded_rectangle(
        [bx1, badge_y, bx2, by2],
        radius=18,
        fill=tuple(style.get("badge_bg", [220, 38, 38, 235])),
    )
    draw.text(
        (bx1 + pad_x - bb[0], badge_y + pad_y - bb[1]),
        badge_text,
        font=badge_font,
        fill=tuple(style.get("badge_fg", [255, 255, 255, 255])),
    )

    # 2. Game title card (wrapped & vertically centered)
    wrapped_lines = textwrap.wrap(game.name, width=22)[:3]
    boxes = [draw.textbbox((0, 0), line, font=title_font) for line in wrapped_lines]
    line_heights = [b[3] - b[1] for b in boxes]

    line_gap_title = 16
    total_th = sum(line_heights) + max(0, len(wrapped_lines) - 1) * line_gap_title
    card_pad = 30
    card_x1 = margin_x
    card_x2 = w - margin_x
    card_y1 = title_y
    card_y2 = title_y + total_th + card_pad * 2
    draw.rounded_rectangle(
        [card_x1, card_y1, card_x2, card_y2],
        radius=24,
        fill=tuple(style.get("card_bg", [15, 23, 42, 210])),
    )

    cur_y = card_y1 + card_pad
    for line, b, lh in zip(wrapped_lines, boxes, line_heights):
        lw = b[2] - b[0]
        draw.text(
            ((w - lw) // 2 - b[0], cur_y - b[1]),
            line,
            font=title_font,
            fill=tuple(style.get("title_fg", [255, 255, 255, 255])),
        )
        cur_y += lh + line_gap_title

    # 3. Bottom metadata card (short date, platforms, hide unknown price)
    short_date = _format_short_date(game.release_date)
    plats = game.platforms or "PC"
    info_lines: list[str] = []
    if short_date and game.price:
        info_lines.append(f"{short_date}   |   {game.price}")
    elif short_date:
        info_lines.append(f"Release: {short_date}")
    elif game.price:
        info_lines.append(f"Price: {game.price}")
    info_lines.append(f"Platforms: {plats}")
    if game.publisher:
        info_lines.append(f"Publisher: {game.publisher}")

    info_pad = 26
    line_gap = 14
    meta_boxes = [draw.textbbox((0, 0), ln, font=meta_font) for ln in info_lines]
    meta_heights = [b[3] - b[1] for b in meta_boxes]
    info_h = sum(meta_heights) + max(0, len(info_lines) - 1) * line_gap + info_pad * 2
    draw.rounded_rectangle(
        [margin_x, info_y, w - margin_x, info_y + info_h],
        radius=24,
        fill=tuple(style.get("card_bg", [15, 23, 42, 210])),
    )

    iy = info_y + info_pad
    for idx, (line, b, mh) in enumerate(zip(info_lines, meta_boxes, meta_heights)):
        color = (
            tuple(style.get("accent_fg", [56, 189, 248, 255]))
            if idx == 0
            else tuple(style.get("meta_fg", [203, 213, 225, 255]))
        )
        lw = b[2] - b[0]
        draw.text(((w - lw) // 2 - b[0], iy - b[1]), line, font=meta_font, fill=color)
        iy += mh + line_gap

    output_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_png, format="PNG")
    return output_png


def pick_music_track() -> Optional[Path]:
    """Return the first free-license music track in assets/music/, if any."""
    if not cfg.music_enabled:
        return None
    music_dir = cfg.assets_dir / "music"
    if not music_dir.exists():
        return None
    for ext in ("*.mp3", "*.wav", "*.m4a", "*.aac"):
        tracks = sorted(music_dir.glob(ext))
        if tracks:
            return tracks[0]
    return None


def _has_audio_stream(video_path: Path) -> bool:
    res = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=index", "-of", "csv=p=0", str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return bool(res.stdout.strip())


def concat_clips(clip_paths: list[Path], output_path: Path) -> Path:
    """Concatenate multiple 9:16 clips into one MP4 using FFmpeg concat demuxer."""
    if not clip_paths:
        raise ValueError("clip_paths cannot be empty")
    if len(clip_paths) == 1:
        return clip_paths[0]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    list_file = output_path.with_suffix(".concat.txt")
    lines = [f"file '{p.resolve().as_posix()}'" for p in clip_paths]
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(list_file), "-c", "copy", str(output_path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    list_file.unlink(missing_ok=True)
    if res.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"FFmpeg concat failed: {res.stderr[-400:].strip()}")
    return output_path


def render_short(
    clip_path: Path,
    game: Game,
    output_path: Path,
    *,
    template_name: str = "weekly_releases",
    voice_path: Optional[Path] = None,
    music_path: Optional[Path] = None,
    captions_path: Optional[Path] = None,
    raw_path: Optional[Path] = None,
) -> Path:
    """
    Composite the 9:16 clip, Pillow overlay, voiceover, and optional music bed
    into the final Short MP4. Deletes `raw_path` once the final MP4 exists.
    """
    template = load_template(template_name)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    overlay_png = output_path.with_suffix(".overlay.png")
    build_overlay_image(game, template, overlay_png)

    duration = max(1.0, get_video_duration(clip_path))
    fade_in = float(template.get("fade_in", 0.4))
    fade_out = float(template.get("fade_out", 0.5))
    fade_out_start = max(0.0, duration - fade_out)

    cmd = ["ffmpeg", "-y", "-i", str(clip_path), "-loop", "1", "-i", str(overlay_png)]

    audio_inputs: list[tuple[int, float]] = []
    next_idx = 2
    if _has_audio_stream(clip_path):
        clip_vol = 0.25 if (voice_path or music_path) else 1.0
        audio_inputs.append((0, clip_vol))

    if voice_path and voice_path.exists():
        cmd.extend(["-i", str(voice_path)])
        audio_inputs.append((next_idx, 1.0))
        next_idx += 1

    if music_path is None:
        music_path = pick_music_track()
    if music_path and music_path.exists():
        cmd.extend(["-stream_loop", "-1", "-i", str(music_path)])
        audio_inputs.append((next_idx, float(cfg.music_volume)))
        next_idx += 1

    sub_filter = ""
    if captions_path and captions_path.exists():
        # Escape Windows drive colon and backslashes for FFmpeg's subtitles filter
        ass_escaped = captions_path.resolve().as_posix().replace(":", r"\:")
        sub_filter = f",subtitles='{ass_escaped}'"

    v_filter = (
        f"[0:v][1:v]overlay=0:0:shortest=1"
        f"{sub_filter},"
        f"fade=t=in:st=0:d={fade_in:.2f},"
        f"fade=t=out:st={fade_out_start:.2f}:d={fade_out:.2f}[vout]"
    )

    filter_parts = [v_filter]
    if len(audio_inputs) == 1:
        idx, vol = audio_inputs[0]
        filter_parts.append(f"[{idx}:a]volume={vol:.2f},alimiter=limit=0.95[aout]")
    elif len(audio_inputs) > 1:
        labels = []
        for idx, vol in audio_inputs:
            lbl = f"a{idx}"
            filter_parts.append(f"[{idx}:a]volume={vol:.2f}[{lbl}]")
            labels.append(f"[{lbl}]")
        filter_parts.append(
            f"{''.join(labels)}amix=inputs={len(audio_inputs)}:duration=first:dropout_transition=2:normalize=0,alimiter=limit=0.95[aout]"
        )

    cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vout]"])
    if audio_inputs:
        cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.append("-an")

    cmd.extend([
        "-t", f"{duration:.3f}",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "21",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(output_path),
    ])

    log.info("Rendering final Short for %s -> %s", game.name, output_path.name)
    res = subprocess.run(
        cmd, capture_output=True, text=True, timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    # Clean up temporary overlay PNG
    if overlay_png.exists():
        overlay_png.unlink(missing_ok=True)

    if res.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(
            f"FFmpeg render failed for {game.name}: {res.stderr[-500:].strip()}"
        )

    # Delete raw download once final MP4 exists
    if raw_path and raw_path.exists():
        raw_path.unlink(missing_ok=True)
        log.info("Deleted raw download: %s", raw_path)

    return output_path
