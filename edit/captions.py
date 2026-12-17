"""
edit/captions.py
Generates word-timed ASS subtitle files where words always come from the
script (never misspelled by ASR), timings come from Whisper (if installed)
or edge-tts WordBoundary, and two sentences are NEVER joined in one caption.
"""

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


def align_script_to_timings(script_text: str, timed_words: list[dict]) -> list[list[dict]]:
    """
    Map script words (preserving exact spelling & sentence boundaries) onto
    `timed_words` (`offset_s`, `duration_s`). Returns a list of sentences,
    where each sentence is a list of word-timing dicts.
    """
    sentences = split_sentences(script_text)
    if not sentences or not timed_words:
        return []

    result: list[list[dict]] = []
    idx = 0
    total_timings = len(timed_words)

    for sent in sentences:
        words = [w for w in sent.split() if w]
        sent_events: list[dict] = []
        for w in words:
            if idx < total_timings:
                t = timed_words[idx]
                sent_events.append(
                    {
                        "offset_s": float(t["offset_s"]),
                        "duration_s": float(t["duration_s"]),
                        "text": w,
                    }
                )
                idx += 1
            elif sent_events:
                prev = sent_events[-1]
                sent_events.append(
                    {
                        "offset_s": prev["offset_s"] + prev["duration_s"],
                        "duration_s": 0.25,
                        "text": w,
                    }
                )
        if sent_events:
            result.append(sent_events)
    return result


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
