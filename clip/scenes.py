"""
clip/scenes.py
Uses PySceneDetect to pick the best 5-8 second highlight segments from a trailer.
"""

from pathlib import Path
import cv2
from scenedetect import ContentDetector, SceneManager, open_video

from core.config import cfg
from core.logger import get_logger

log = get_logger(__name__)


def get_video_duration(video_path: Path) -> float:
    """Return video duration in seconds using OpenCV."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
        return float(frames / fps) if fps > 0 else 0.0
    finally:
        cap.release()


def pick_best_segments(
    video_path: Path,
    min_dur: float | None = None,
    max_dur: float | None = None,
    top_k: int = 1,
) -> list[tuple[float, float]]:
    """
    Detect scene cuts and return up to `top_k` `(start_sec, end_sec)` segments
    within `[min_dur, max_dur]` seconds.
    """
    min_d = float(min_dur if min_dur is not None else cfg.clip_duration_min)
    max_d = float(max_dur if max_dur is not None else cfg.clip_duration_max)
    total_dur = get_video_duration(video_path)

    if total_dur <= 0:
        raise RuntimeError(f"Video has zero duration: {video_path}")

    if total_dur <= min_d:
        return [(0.0, round(total_dur, 3))]

    video = open_video(str(video_path))
    scene_manager = SceneManager()
    scene_manager.add_detector(ContentDetector(threshold=27.0))
    scene_manager.detect_scenes(video, show_progress=False)
    raw_scenes = scene_manager.get_scene_list()

    candidates: list[tuple[float, float, float]] = []
    skip_intro = 2.0 if total_dur > 12.0 else 0.0
    mid_point = total_dur * 0.5

    for start_tc, end_tc in raw_scenes:
        s = max(skip_intro, start_tc.get_seconds())
        e = end_tc.get_seconds()
        dur = e - s
        if dur < min_d:
            continue
        if dur > max_d:
            # Take the center slice of a long scene
            center = (s + e) / 2.0
            s = max(skip_intro, center - (max_d / 2.0))
            e = min(total_dur, s + max_d)
            dur = e - s
        # Prefer segments near the middle of the trailer and close to max_d
        dist_from_mid = abs(((s + e) / 2.0) - mid_point) / max(total_dur, 1.0)
        score = (dur / max_d) - (0.5 * dist_from_mid)
        candidates.append((score, round(s, 3), round(e, 3)))

    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        picked = [(s, e) for _, s, e in candidates[:top_k]]
        log.info("Picked %d scene segment(s) from %s: %s", len(picked), video_path.name, picked)
        return picked

    # Fallback: single continuous shot or short cuts -> pick a centered slice
    target_d = min(max_d, total_dur - skip_intro)
    start = max(0.0, (total_dur - target_d) / 2.0)
    end = min(total_dur, start + target_d)
    fallback = [(round(start, 3), round(end, 3))]
    log.info("No long scenes detected in %s; using centered slice: %s", video_path.name, fallback)
    return fallback


def pick_cuts_for_duration(
    video_path: Path,
    target_duration: float,
    min_cuts: int = 5,
    max_cuts: int = 7,
) -> list[tuple[float, float]]:
    """
    Pick `min_cuts..max_cuts` short (2.5-4.5s) highlight cuts from `video_path`
    whose total length matches `target_duration` (e.g. voiceover length + 1s).
    """
    total_dur = get_video_duration(video_path)
    if total_dur <= 0:
        raise RuntimeError(f"Video has zero duration: {video_path}")

    target = max(4.0, float(target_duration))
    if total_dur <= target:
        return [(0.0, round(total_dur, 3))]

    num_cuts = max(min_cuts, min(max_cuts, int(round(target / 3.5))))
    cut_len = target / num_cuts
    skip_intro = 2.0 if total_dur > 12.0 else 0.0
    usable = max(1.0, total_dur - skip_intro - cut_len)

    # Try PySceneDetect cuts first, then fill evenly across the trailer
    video = open_video(str(video_path))
    scene_manager = SceneManager()
    scene_manager.add_detector(ContentDetector(threshold=27.0))
    scene_manager.detect_scenes(video, show_progress=False)
    raw_scenes = scene_manager.get_scene_list()

    scene_starts: list[float] = []
    for start_tc, end_tc in raw_scenes:
        s = start_tc.get_seconds()
        e = end_tc.get_seconds()
        if s >= skip_intro and (e - s) >= min(2.0, cut_len):
            scene_starts.append(min(s, total_dur - cut_len))

    cuts: list[tuple[float, float]] = []
    if len(scene_starts) >= num_cuts:
        step = len(scene_starts) / num_cuts
        for i in range(num_cuts):
            s = scene_starts[int(i * step)]
            cuts.append((round(s, 3), round(min(total_dur, s + cut_len), 3)))
    else:
        step = usable / max(1, num_cuts - 1) if num_cuts > 1 else 0.0
        for i in range(num_cuts):
            s = skip_intro + (i * step)
            cuts.append((round(s, 3), round(min(total_dur, s + cut_len), 3)))

    log.info(
        "Picked %d cuts (target=%.1fs) from %s",
        len(cuts),
        target,
        video_path.name,
    )
    return cuts
