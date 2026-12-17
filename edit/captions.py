"""
edit/captions.py
Generates word-timed ASS subtitle files where words always come from the
script (never misspelled by ASR), timings come from Whisper (if installed)
or edge-tts WordBoundary, and two sentences are NEVER joined in one caption.
"""

from difflib import SequenceMatcher
from pathlib import Path
import re
from typing import Iterable, Optional


def split_sentences(text: str) -> list[str]:
    """Split script text into clean non-empty sentences."""
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return [p.strip() for p in parts if p.strip()]


def _format_ass_time(seconds: float) -> str:
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def extract_whisper_word_timings(audio_path: Path, model_size: str = "tiny") -> list[dict]:
    """
    Extract word-level `(offset_s, duration_s)` timings using faster-whisper if installed.
    Returns [] if faster-whisper is not installed.
    """
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return []

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(audio_path), word_timestamps=True)
    timings: list[dict] = []
    for seg in segments:
        for w in getattr(seg, "words", None) or []:
            timings.append(
                {
                    "offset_s": float(w.start),
                    "duration_s": max(0.05, float(w.end) - float(w.start)),
                    "text": str(w.word).strip(),
                }
            )
    return timings


def _norm_token(token: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (token or "").lower())


def align_script_to_timings(script_text: str, timed_words: list[dict]) -> list[list[dict]]:
    """
    Align script words (preserving exact spelling & sentence boundaries) onto
    Whisper `timed_words` (`offset_s`, `duration_s`, `text`) by matching text
    via SequenceMatcher, not blind index position.
    Keeps every script word, keeps times monotonic, and never crosses sentences.
    """
    sentences = split_sentences(script_text)
    if not sentences or not timed_words:
        return []

    # Flatten script words while remembering which sentence each word belongs to
    script_words: list[tuple[int, str]] = []
    for s_idx, sent in enumerate(sentences):
        for w in sent.split():
            if w:
                script_words.append((s_idx, w))

    if not script_words:
        return []

    # Build normalized token streams; split hyphenated script words (e.g. "next-gen")
    # onto matching sub-tokens while keeping the original script word intact.
    script_norm = [_norm_token(w) for _, w in script_words]
    whisper_norm = [_norm_token(t.get("text", "")) for t in timed_words]

    # Map each script word index -> (offset_s, duration_s) from matched Whisper tokens
    matched: dict[int, tuple[float, float]] = {}
    matcher = SequenceMatcher(None, script_norm, whisper_norm, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                tw = timed_words[j1 + k]
                matched[i1 + k] = (float(tw["offset_s"]), max(0.05, float(tw["duration_s"])))
        elif tag == "replace":
            # Handle hyphenated script words split by Whisper (e.g. "next-gen" -> "next", "gen")
            # or a 1-to-many / many-to-many span by matching sub-tokens or spanning the window
            if (i2 - i1) == 1 and (j2 - j1) >= 1:
                first_tw = timed_words[j1]
                last_tw = timed_words[j2 - 1]
                start_t = float(first_tw["offset_s"])
                end_t = float(last_tw["offset_s"]) + max(0.05, float(last_tw["duration_s"]))
                matched[i1] = (start_t, max(0.08, end_t - start_t))

    # Fill any unmatched script words (e.g. missed by Whisper or numbers) monotonically
    total_end = float(timed_words[-1]["offset_s"]) + max(0.25, float(timed_words[-1]["duration_s"]))
    total_start = float(timed_words[0]["offset_s"])

    assigned: list[tuple[float, float]] = [(0.0, 0.25)] * len(script_words)
    n = len(script_words)

    # First copy matched timings
    for idx, (s_t, d_t) in matched.items():
        assigned[idx] = (s_t, d_t)

    # Interpolate contiguous unmatched spans between surrounding matched anchors
    i = 0
    while i < n:
        if i in matched:
            i += 1
            continue
        span_start = i
        while i < n and i not in matched:
            i += 1
        span_end = i  # exclusive
        count = span_end - span_start

        left_end = (
            assigned[span_start - 1][0] + assigned[span_start - 1][1]
            if span_start > 0
            else total_start
        )
        right_start = (
            assigned[span_end][0]
            if span_end < n
            else max(left_end + 0.25 * count, total_end)
        )
        window = max(0.15 * count, right_start - left_end)
        step = window / count
        for k in range(count):
            assigned[span_start + k] = (left_end + k * step, max(0.08, step * 0.9))

    # Enforce strict monotonic order and group back by sentence
    per_sentence: list[list[dict]] = [[] for _ in sentences]
    prev_t = 0.0
    for idx, (s_idx, word) in enumerate(script_words):
        off, dur = assigned[idx]
        if off < prev_t:
            off = prev_t
        per_sentence[s_idx].append(
            {"offset_s": round(off, 3), "duration_s": round(max(0.08, dur), 3), "text": word}
        )
        prev_t = off + 0.02

    return [g for g in per_sentence if g]


def build_ass_captions(
    sentence_groups: Iterable[Iterable[dict]],
    output_ass: Path,
    *,
    words_per_chunk: int = 3,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
) -> Optional[Path]:
    """
    Convert per-sentence word-timing lists into a styled `.ass` subtitle file.
    Accepts either a list of sentence word-lists `[[{offset_s, duration_s, text}, ...], ...]`
    or a flat list of word dicts (treated as one sentence).
    Never joins two sentences in the same caption line.
    """
    raw = list(sentence_groups)
    if not raw:
        return None

    # Normalize flat list of dicts -> single sentence group for backwards compatibility
    if isinstance(raw[0], dict):
        groups = [[e for e in raw if (e.get("text") or "").strip()]]
    else:
        groups = [[e for e in g if (e.get("text") or "").strip()] for g in raw]
    groups = [g for g in groups if g]
    if not groups:
        return None

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {play_res_x}\n"
        f"PlayResY: {play_res_y}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Shorts,Arial,64,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,5,2,2,60,60,460,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    dialogue_lines: list[str] = []
    for sent_events in groups:
        for i in range(0, len(sent_events), words_per_chunk):
            chunk = sent_events[i : i + words_per_chunk]
            start_s = float(chunk[0]["offset_s"])
            last = chunk[-1]
            end_s = float(last["offset_s"]) + max(0.25, float(last["duration_s"]))
            if i + words_per_chunk < len(sent_events):
                next_start = float(sent_events[i + words_per_chunk]["offset_s"])
                end_s = min(end_s, max(start_s + 0.15, next_start))

            text = " ".join(w["text"].strip() for w in chunk)
            dialogue_lines.append(
                f"Dialogue: 0,{_format_ass_time(start_s)},{_format_ass_time(end_s)},Shorts,,0,0,0,,{text}"
            )

    output_ass.parent.mkdir(parents=True, exist_ok=True)
    output_ass.write_text(header + "\n".join(dialogue_lines) + "\n", encoding="utf-8")
    return output_ass
