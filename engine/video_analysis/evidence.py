"""Screenshots of the moment each issue shows."""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import config

SEEK_WINDOW_S = 10.0  # how far back from `t` to look for the frame on screen at `t`


def grab_frame(video: Path, t: float, out: Path, long_side: int = 1280) -> bool:
    """Save the frame at `t` seconds as a JPEG no larger than `long_side` on its longer edge."""
    out.parent.mkdir(parents=True, exist_ok=True)
    scale = (f"scale='if(gte(iw,ih),min({long_side},iw),-2)':"
             f"'if(gte(iw,ih),-2,min({long_side},ih))'")
    t = max(0.0, t)
    # What a player shows at `t` is the last frame at or before it. A plain `-ss t` returns the first
    # frame at or after it, which on recordings that only write a frame when the screen changes
    # (simctl, browser capture) is the *next* screen. So decode a short run ending at `t` and keep
    # the last frame (`-update 1` overwrites the file each time).
    window = min(t, SEEK_WINDOW_S)
    pick = ["-ss", f"{t - window:.3f}", "-i", str(video), "-vf",
            f"select='lte(t,{window + 0.001:.3f})',{scale}", "-fps_mode", "passthrough", "-update", "1"]
    plain = ["-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-vf", scale]
    for args in (pick, plain):
        out.unlink(missing_ok=True)
        cmd = [config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args, "-q:v", "3", str(out)]
        try:
            done = subprocess.run(cmd, capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            return False
        if done.returncode == 0 and out.exists() and out.stat().st_size > 0:
            return True
    return False
