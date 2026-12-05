"""How a recording is cut into clips for the model, and what a run should cost."""
from __future__ import annotations

import math

from .models import cost_usd, locate_model

# Gemini 3 video tokens per frame by media resolution, plus audio tokens per second.
TOKENS_PER_FRAME = {"high": 280, "medium": 70, "low": 70}
AUDIO_TOKENS_PER_S = 32
# Keep each clip's prompt well under the 200k-token price step and the point where recall drops.
CLIP_TOKEN_BUDGET = 120_000
MIN_CLIP_S, MAX_CLIP_S = 60.0, 900.0
# Each clip after the first starts this much early, so nothing at a boundary is cut in half.
OVERLAP_S = 5.0


def tokens_per_second(fps: float, resolution: str = "high", has_audio: bool = True) -> float:
    return fps * TOKENS_PER_FRAME[resolution] + (AUDIO_TOKENS_PER_S if has_audio else 0)


def clip_plan(start: float, end: float, fps: float, resolution: str = "high",
              has_audio: bool = True, budget: int = CLIP_TOKEN_BUDGET) -> list[tuple[float, float]]:
    """Equal clips covering [start, end] in whole seconds, each within the token budget."""
    start, end = float(math.floor(start)), float(math.ceil(end))
    span = end - start
    longest = min(MAX_CLIP_S, max(MIN_CLIP_S, budget / tokens_per_second(fps, resolution, has_audio)))
    n = max(1, math.ceil(span / longest - 1e-9))
    size = span / n
    clips = []
    for i in range(n):
        s = start + round(i * size)
        e = end if i == n - 1 else start + round((i + 1) * size)
        clips.append((max(start, s - OVERLAP_S) if i else s, e))
    return clips


# Rough per-run constants, calibrated on real runs; see README "Estimates".
PROMPT_TOKENS = 4_000
# Per model, measured 2026-12-04: output tokens (thinking included) and seconds for one 6-minute
# clip at 1 fps; how many issues it finds relative to Neon; output tokens per second when merging.
MODEL_PROFILE = {
    "gemini-4-neon": (20_000, 185.0, 1.0, 125.0),
    "gemini-4-carbon": (14_000, 175.0, 0.6, 125.0),
    "gemini-4-hydrogen": (12_000, 75.0, 0.7, 230.0),
    "gemini-3.1-pro-preview": (9_000, 75.0, 0.15, 150.0),
    "gemini-3.8-flash": (5_000, 55.0, 0.2, 230.0),
}
DEFAULT_PROFILE = (15_000, 180.0, 1.0, 125.0)
MERGE_IN_PER_CLIP = 5_000
MERGE_OUT_BASE, MERGE_OUT_PER_ISSUE = 4_000, 450   # a 95-issue merge wrote 46k tokens
ISSUES_PER_MINUTE = 2.5                            # Neon on a busy 36-minute desktop recording: 95
CHECK_WINDOW_S = 26.0
CHECK_OUT, CHECK_SECONDS = 1_500, 15.0
LOCATE_IN, LOCATE_OUT, LOCATE_SECONDS = 2_500, 600, 5.0
UPLOAD_MB_PER_S = 2.0
CLIP_WORKERS, CHECK_WORKERS = 6, 10


def estimate(r, size_bytes: int, has_audio: bool = True, upload_cached: bool = False) -> dict:
    """Expected clips, tokens, cost and minutes for resolved settings `r` (a settings.Resolved)."""
    clips = clip_plan(r.start_s, r.end_s, r.fps, r.media_resolution, has_audio)
    tps = tokens_per_second(r.fps, r.media_resolution, has_audio)
    span_min = (r.end_s - r.start_s) / 60
    clip_out, clip_seconds, finds, merge_speed = MODEL_PROFILE.get(r.model, DEFAULT_PROFILE)
    issues = max(4, round(span_min * ISSUES_PER_MINUTE * finds))

    calls = [(r.model, (e - s) * tps + PROMPT_TOKENS, clip_out) for s, e in clips]
    merge_out = MERGE_OUT_BASE + MERGE_OUT_PER_ISSUE * issues
    calls.append((r.model, len(clips) * MERGE_IN_PER_CLIP + PROMPT_TOKENS, merge_out))
    if r.verify:
        check_in = CHECK_WINDOW_S * tokens_per_second(r.verify_fps, r.media_resolution, has_audio)
        calls += [(r.verify_model, check_in + PROMPT_TOKENS, CHECK_OUT)] * issues
    calls += [(locate_model(), LOCATE_IN, LOCATE_OUT)] * issues
    costs = [cost_usd(m, int(i), int(o)) for m, i, o in calls]
    cost = None if any(c is None for c in costs) else round(sum(costs), 2)

    seconds = 0.0 if upload_cached else size_bytes / 1e6 / UPLOAD_MB_PER_S
    seconds += math.ceil(len(clips) / CLIP_WORKERS) * clip_seconds + 30 + merge_out / merge_speed
    rounds = math.ceil(issues / CHECK_WORKERS)
    seconds += rounds * (LOCATE_SECONDS + (CHECK_SECONDS if r.verify else 0))
    return {
        "model": r.model,
        "verify_model": r.verify_model if r.verify else None,
        "fps": r.fps,
        "clips": len(clips),
        "tokens_in": int(sum(i for _, i, _ in calls)),
        "cost_usd": cost,
        "minutes": round(seconds / 60, 1),
        "note": "rough; real cost depends on how much happens on screen",
    }
