"""Screenshots of the moment each issue shows."""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import config


def grab_frame(video: Path, t: float, out: Path, long_side: int = 1280) -> bool:
    """Save the frame at `t` seconds as a JPEG no larger than `long_side` on its longer edge."""
    out.parent.mkdir(parents=True, exist_ok=True)
    scale = (f"scale='if(gte(iw,ih),min({long_side},iw),-2)':"
             f"'if(gte(iw,ih),-2,min({long_side},ih))'")
    cmd = [config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0.0, t):.2f}",
           "-i", str(video), "-frames:v", "1", "-vf", scale, "-q:v", "3", str(out)]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0 and out.exists() and out.stat().st_size > 0
