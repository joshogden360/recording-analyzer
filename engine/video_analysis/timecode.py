"""MM:SS and H:MM:SS <-> seconds. Models read and write video times as MM:SS."""
from __future__ import annotations

import re

_TC = re.compile(r"^\s*(?:(\d+):)?(\d{1,4}):(\d{1,2}(?:\.\d+)?)\s*$")


def to_seconds(value) -> float | None:
    """Parse '12:03', '1:02:03', '75:30', '42', '42.5s' or a number; None if it isn't a time."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    text = str(value).strip()
    if not text:
        return None
    m = _TC.match(text)
    if m:
        hours, minutes, seconds = m.groups()
        return int(hours or 0) * 3600 + int(minutes) * 60 + float(seconds)
    try:
        number = float(text.rstrip("sS"))
    except ValueError:
        return None
    return number if number >= 0 else None


def fmt(seconds: float | None, hours: bool = False) -> str:
    """12:03, or 1:02:03 past an hour (or always, with hours=True)."""
    if seconds is None:
        return ""
    total = int(max(0.0, seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    if h or hours:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def label(duration_s: float) -> str:
    """How to ask a model for times in a recording this long."""
    return "H:MM:SS" if duration_s >= 3600 else "MM:SS"
