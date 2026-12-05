"""Keys, paths and binaries. Reads ~/.env.local the same way the ingestion pipeline does."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def _load_env_local() -> None:
    """Fill unset env vars from the first .env.local found; the key lives there, never in git."""
    home = Path.home()
    for env_file in (home / ".openclaw" / "workspace" / ".env.local",
                     home / ".env.local",
                     home / "Desktop" / "Programming" / "clawd-ops" / ".env.local"):
        try:
            lines = env_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.removeprefix("export ").partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))
        return


_load_env_local()


def api_key() -> str:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""


DATA_DIR = Path(os.environ.get("VA_DATA_DIR")
                or Path.home() / ".openclaw" / "workspace" / "data" / "video_analysis")


def _binary(env: str, name: str) -> str:
    return os.environ.get(env) or shutil.which(name) or name


FFMPEG = _binary("VA_FFMPEG", "ffmpeg")
FFPROBE = _binary("VA_FFPROBE", "ffprobe")

# Leave uploaded videos in the Gemini Files API (Google deletes them after 48 h) so a re-run
# with other settings skips the upload. Set VA_KEEP_UPLOADS=0 to delete them after each run.
KEEP_UPLOADS = os.environ.get("VA_KEEP_UPLOADS", "1") != "0"
