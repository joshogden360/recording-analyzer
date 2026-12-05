"""Sharper times for the transcript.

Gemini hears the narration well but dates it only to whole seconds, and its end times are loose: a
sentence can end a second or two before the voice stops. The audio itself says when the voice is on, so
each segment is snapped to the stretch of sound it belongs to. No speech model is needed, only ffmpeg.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import config
from .schema import SpeechSegment

SNAP_S = 1.5           # a segment is only moved to sound that starts this close to its stated start
JOIN_GAP_S = 0.6       # pauses shorter than this stay inside one segment
MIN_SOUND_S = 0.15     # shorter blips (clicks, beeps) are not speech
ABOVE_PEAK_DB = 35     # "sound" is within this many dB of the loudest part of the track
FLOOR_DB, CEIL_DB = -50.0, -25.0


def voiced_intervals(video: Path, start_s: float, end_s: float, peak_db: float) -> list[tuple[float, float]]:
    """(start, end) seconds, in the video's own time, where the audio is clearly louder than the background."""
    threshold = min(CEIL_DB, max(FLOOR_DB, peak_db - ABOVE_PEAK_DB))
    cmd = [config.FFMPEG, "-hide_banner", "-nostats", "-ss", f"{start_s:.3f}", "-i", str(video), "-t",
           f"{end_s - start_s:.3f}", "-map", "0:a:0", "-vn", "-af",
           f"silencedetect=noise={threshold:.0f}dB:d=0.15", "-f", "null", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=900).stderr
    except subprocess.TimeoutExpired:
        return []
    silences: list[tuple[float, float | None]] = []
    for line in out.splitlines():
        if m := re.search(r"silence_start:\s*(-?[0-9.]+)", line):
            silences.append((max(0.0, float(m.group(1))), None))
        elif (m := re.search(r"silence_end:\s*(-?[0-9.]+)", line)) and silences and silences[-1][1] is None:
            silences[-1] = (silences[-1][0], float(m.group(1)))
    total = end_s - start_s
    voiced, cursor = [], 0.0
    for s, e in silences:
        if s - cursor >= MIN_SOUND_S:
            voiced.append((cursor + start_s, s + start_s))
        cursor = total if e is None else e
    if total - cursor >= MIN_SOUND_S:
        voiced.append((cursor + start_s, end_s))
    return voiced


def refine(speech: list[SpeechSegment], voiced: list[tuple[float, float]]) -> int:
    """Move each segment's start and end onto the sound it belongs to. Returns how many were moved."""
    moved = 0
    for n, seg in enumerate(speech):
        near = [(abs(s - seg.start_s), i) for i, (s, e) in enumerate(voiced)
                if s - SNAP_S <= seg.start_s <= e + SNAP_S - 0.0 and abs(s - seg.start_s) <= SNAP_S]
        if not near:
            continue
        first = min(near)[1]
        limit = speech[n + 1].start_s - 0.25 if n + 1 < len(speech) else float("inf")
        last = first
        while (last + 1 < len(voiced) and voiced[last + 1][0] - voiced[last][1] <= JOIN_GAP_S
               and voiced[last + 1][0] < limit):
            last += 1
        seg.start_s = round(voiced[first][0], 2)
        seg.end_s = round(voiced[last][1], 2)
        moved += 1
    return moved
