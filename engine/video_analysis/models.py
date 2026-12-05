"""Model prices and the depth presets the UI offers."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens, paid tier. Output includes thinking tokens."""
    inp: float
    out: float
    long_inp: float | None = None   # applies when one prompt exceeds long_threshold tokens
    long_out: float | None = None
    long_threshold: int = 200_000
    since: str = "2000-01-01"       # ISO date this price takes effect


# From the Gemini API pricing page, read 2026-12-04.
PRICES: dict[str, list[Price]] = {
    "gemini-3.1-pro-preview": [Price(2.00, 12.00, 4.00, 18.00)],
    "gemini-4-carbon": [Price(4.00, 20.00)],
    "gemini-4-neon": [Price(3.00, 15.00)],
    "gemini-4-hydrogen": [Price(1.50, 7.50)],
    "gemini-3.8-flash": [Price(0.75, 3.75), Price(1.50, 7.50, since="2027-01-01")],
    "gemini-3-flash-preview": [Price(0.50, 3.00)],
}


def price_for(model: str, on: date | None = None) -> Price | None:
    schedule = PRICES.get(model)
    if not schedule:
        return None
    today = (on or date.today()).isoformat()
    current = [p for p in schedule if p.since <= today]
    return current[-1] if current else schedule[0]


def cost_usd(model: str, tokens_in: int, tokens_out: int, on: date | None = None) -> float | None:
    """Cost of one call, or None for a model with no known price."""
    p = price_for(model, on)
    if p is None:
        return None
    long = p.long_inp is not None and tokens_in > p.long_threshold
    rate_in = p.long_inp if long else p.inp
    rate_out = (p.long_out or p.out) if long else p.out
    return tokens_in * rate_in / 1e6 + tokens_out * rate_out / 1e6


@dataclass(frozen=True)
class Preset:
    label: str
    about: str
    model: str
    verify: bool
    fps_short: float          # frames per second the model sees, recordings up to SHORT_VIDEO_S
    fps_long: float           # ... and longer ones
    verify_model: str | None = None   # None: the analysis model
    verify_fps: float = 2.0


SHORT_VIDEO_S = 300.0

# Chosen on 2026-12-04 from one 6-minute window of a real 36-minute desktop recording (06:00-12:00,
# 1 fps, same prompt): Neon logged 23 problems ($0.63, 184 s), Hydrogen 16 ($0.25, 71 s),
# Carbon 14 ($0.71, 172 s), 3.8 Flash 4 ($0.10), 3.1 Pro 3 ($0.31). Re-run the comparison when
# models change: the README says how.
PRESETS: dict[str, Preset] = {
    "fast": Preset(
        "Fast", "One pass with a quick model, no re-watch. A first look in minutes.",
        model="gemini-4-hydrogen", verify=False, fps_short=2, fps_long=1),
    "balanced": Preset(
        "Balanced", "The model that found the most problems in testing; a quicker model then re-watches "
        "each one to confirm it.",
        model="gemini-4-neon", verify=True, fps_short=2, fps_long=1, verify_model="gemini-4-hydrogen"),
    "thorough": Preset(
        "Thorough", "More frames per second, and the same model re-watches each issue to confirm it. "
        "For short or critical recordings.",
        model="gemini-4-neon", verify=True, fps_short=3, fps_long=2, verify_fps=3),
}
DEFAULT_DEPTH = "balanced"

# Finds the on-screen box for each issue in its screenshot: a simple perception task.
LOCATE_MODEL = "gemini-3.8-flash"


def locate_model() -> str:
    return os.environ.get("VA_LOCATE_MODEL") or LOCATE_MODEL
