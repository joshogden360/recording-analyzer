"""Facts about a recording from ffprobe/ffmpeg, and a first guess at the device it shows."""
from __future__ import annotations

import json
import re
import subprocess
from fractions import Fraction
from pathlib import Path

from . import config

SILENT_PEAK_DB = -60.0

# Containers the Gemini Files API takes as-is; anything else is remuxed to MP4 first.
SUPPORTED_MIME = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mov", ".webm": "video/webm",
    ".avi": "video/avi", ".mpeg": "video/mpeg", ".mpg": "video/mpg", ".wmv": "video/wmv",
    ".3gp": "video/3gpp", ".flv": "video/x-flv",
}


class ProbeError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: float = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)


def _rate(value: str | None) -> float:
    try:
        f = Fraction(value or "0")
    except (ValueError, ZeroDivisionError):
        return 0.0
    return float(f) if f > 0 else 0.0


def probe(path: str | Path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise ProbeError(f"not a file: {path}")
    out = _run([config.FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                str(path)], timeout=120)
    if out.returncode != 0:
        raise ProbeError(f"ffprobe could not read {path.name}: {out.stderr.strip()[:300]}")
    data = json.loads(out.stdout or "{}")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    if video is None:
        raise ProbeError(f"{path.name} has no video stream")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})

    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    rotation = 0
    for side in video.get("side_data_list") or []:
        if "rotation" in side:
            rotation = int(float(side["rotation"]))
    if not rotation:
        try:
            rotation = int(float((video.get("tags") or {}).get("rotate", 0)))
        except ValueError:
            rotation = 0
    if abs(rotation) % 180 == 90:  # phones store portrait video as rotated landscape
        width, height = height, width

    duration = float(fmt.get("duration") or video.get("duration") or 0)
    duration_from = "header"
    if duration <= 0:   # written as a stream, like a browser (MediaRecorder) recording: no length, no index
        duration, duration_from = packets_span(path), "packets"
    if duration <= 0:
        raise ProbeError(f"{path.name}: could not tell how long the video is")
    return {
        "name": path.name,
        "path": str(path.resolve()),
        "size_bytes": path.stat().st_size,
        "duration_s": round(duration, 3),
        "duration_from": duration_from,
        "width": width,
        "height": height,
        "fps": round(_rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")), 3),
        "rotation": rotation,
        "video_codec": video.get("codec_name", ""),
        "container": fmt.get("format_name", ""),
        "has_audio": audio is not None,
        "audio_codec": (audio or {}).get("codec_name", ""),
        "mime_type": SUPPORTED_MIME.get(path.suffix.lower(), ""),
    }


def packets_span(path: str | Path) -> float:
    """Seconds from the first video packet to the end of the last, read without decoding. For files whose
    header gives no duration."""
    out = _run([config.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                "packet=pts_time,duration_time", "-of", "compact=p=0", str(path)], timeout=600)
    first, end = None, 0.0
    for line in out.stdout.splitlines():
        fields = dict(f.split("=", 1) for f in line.strip().split("|") if "=" in f)
        try:
            pts = float(fields.get("pts_time", ""))
        except ValueError:
            continue
        try:
            length = float(fields.get("duration_time", ""))
        except ValueError:
            length = 0.0
        first = pts if first is None else min(first, pts)
        end = max(end, pts + length)
    return round(end - first, 3) if first is not None else 0.0


def audio_levels(path: str | Path, start: float | None = None, end: float | None = None) -> dict:
    """Peak and mean loudness of the first audio track; peak <= SILENT_PEAK_DB means no narration."""
    cmd = [config.FFMPEG, "-hide_banner", "-nostats"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path)]
    if end is not None:
        cmd += ["-t", f"{end - (start or 0):.3f}"]
    cmd += ["-map", "0:a:0", "-vn", "-sn", "-dn", "-af", "volumedetect", "-f", "null", "-"]
    out = _run(cmd, timeout=900)

    def level(name: str) -> float | None:
        m = re.search(rf"{name}:\s*(-?[0-9.]+|-inf) dB", out.stderr)
        if not m:
            return None
        return -120.0 if m.group(1) == "-inf" else float(m.group(1))

    return {"peak_db": level("max_volume"), "mean_db": level("mean_volume")}


def guess_device(width: int, height: int) -> dict:
    """mobile / tablet / desktop from the frame shape. Settings can override it."""
    if not width or not height:
        return {"type": "desktop", "confidence": "low", "reason": "frame size unknown"}
    aspect = max(width, height) / min(width, height)
    size = f"{width}×{height}"
    if height > width:
        if aspect >= 1.6:
            return {"type": "mobile", "confidence": "high", "reason": f"portrait {size}, phone-shaped"}
        return {"type": "tablet", "confidence": "medium", "reason": f"portrait {size}, tablet-shaped"}
    if aspect <= 1.45:
        return {"type": "tablet", "confidence": "low",
                "reason": f"landscape {size}, close to a tablet's 4:3"}
    return {"type": "desktop", "confidence": "medium", "reason": f"landscape {size}"}


def ensure_uploadable(path: Path, info: dict, work_dir: Path) -> tuple[Path, str]:
    """The file to upload and its MIME type. A container Gemini does not take, or a file written as a stream
    (no duration or index, like a browser recording), is copied into a proper file first, and only as a last
    resort re-encoded. The copy is also what screenshots are taken from."""
    streamed = info.get("duration_from") == "packets"
    if info.get("mime_type") and not streamed:
        return path, info["mime_type"]
    attempts = []
    if info.get("mime_type") == "video/webm":   # same VP8/VP9 and Opus, now with a duration and an index
        attempts.append(("webm", "video/webm", ["-c", "copy"]))
    attempts += [("mp4", "video/mp4", ["-c", "copy", "-movflags", "+faststart"]),
                 ("mp4", "video/mp4", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                                       "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart"])]
    for ext, mime, _ in attempts:   # made by an earlier run of this job
        if (work_dir / f"{path.stem}.upload.{ext}").exists():
            return work_dir / f"{path.stem}.upload.{ext}", mime
    error = ""
    for ext, mime, args in attempts:
        target, partial = work_dir / f"{path.stem}.upload.{ext}", work_dir / f"{path.stem}.partial.{ext}"
        out = _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
                    "-map", "0:v:0", "-map", "0:a:0?", *args, str(partial)], timeout=3600)
        if out.returncode == 0:
            partial.replace(target)
            return target, mime
        partial.unlink(missing_ok=True)
        error = out.stderr.strip()[:300]
    raise ProbeError(f"could not convert {path.name} for upload: {error}")
