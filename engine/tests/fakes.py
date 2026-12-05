"""Test doubles: a scripted stand-in for Gemini and generated test videos."""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

from video_analysis import config
from video_analysis.errors import LLMError
from video_analysis.timecode import fmt


def make_video(path: Path, seconds: int = 20, size: str = "390x844", audio: str | None = "sine",
               rate: int = 10) -> Path:
    """A testsrc2 video; audio 'sine' (audible), 'silent' (digital silence) or None (no track)."""
    cmd = [config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]
    if audio == "sine":
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=16000:duration={seconds}"]
    elif audio == "silent":
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r=16000:cl=mono:d={seconds}"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    subprocess.run(cmd + [str(path)], check=True, capture_output=True)
    return path


def make_streamed_webm(path: Path, seconds: int = 20, size: str = "1280x720", rate: int = 10) -> Path:
    """A VP8 WebM written to a pipe, as a browser's MediaRecorder writes one: no duration, no index, no audio."""
    cmd = [config.FFMPEG, "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}",
           "-c:v", "libvpx", "-deadline", "realtime", "-b:v", "500k", "-f", "webm", "pipe:1"]
    path.write_bytes(subprocess.run(cmd, check=True, capture_output=True).stdout)
    return path


class FakeLLM:
    """Answers each pass with fixed content placed inside the clip it was shown."""

    def __init__(self, refute: tuple[str, ...] = (), fail_clip_starting_at: float | None = None):
        self.refute = refute
        self.fail_clip_starting_at = fail_clip_starting_at
        self.calls: list[dict] = []
        self.uploads = 0
        self.uploaded: list[tuple[str, str]] = []   # (file name, MIME type)
        self._lock = threading.Lock()

    def upload(self, path, mime_type, cancel=None):
        self.uploads += 1
        self.uploaded.append((Path(path).name, mime_type))
        return {"name": "files/fake", "uri": "fake://video", "mime_type": mime_type, "reused": False,
                "seconds": 0.0}

    def video_part(self, file_ref, start, end, fps):
        return {"uri": file_ref["uri"], "start": start, "end": end, "fps": fps}

    def image_part(self, path):
        return {"image": str(path)}

    def generate(self, model, contents, *, schema, label, stage, cancel=None, **_):
        video = contents[0] if isinstance(contents[0], dict) else None
        prompt = contents[-1]
        if stage == "watch":
            s = video["start"]
            if self.fail_clip_starting_at is not None and abs(s - self.fail_clip_starting_at) < 1:
                raise LLMError(f"{label}: 400 INVALID_ARGUMENT (scripted)")
            data = {
                "device_observed": "iPhone 15 simulator",
                "events": [{"t": fmt(s + 1), "kind": "Tap", "screen": "Profile", "text": "Taps Save"},
                           {"t": fmt(s + 3), "kind": "navigation", "screen": "Home", "text": "Back to Home"}],
                "observations": [{"t": fmt(s + 2), "title": "Save does nothing", "severity": "major",
                                  "category": "bug", "evidence": '"Save" stays pressed', "confidence": "high"}],
                "speech": [{"t": fmt(s + 4), "t_end": fmt(s + 6), "text": "this should have saved"}],
            }
        elif stage == "merge":
            data = {
                "summary": "The tester edited a profile; saving failed.",
                "device_observed": "iPhone 15 simulator",
                "flows": [{"name": "Edit profile", "start": "00:00", "end": "00:18", "outcome": "failed"}],
                "issues": [
                    {"title": "Header overlaps the notch", "severity": "cosmetic", "category": "layout",
                     "confidence": "medium", "screen": "Home", "occurrences": [{"start": "00:15", "end": "00:18"}],
                     "description": "The header sits under the notch."},
                    {"title": "Save does nothing", "severity": "high", "category": "functional",
                     "confidence": "high", "screen": "Profile",
                     "occurrences": [{"start": "00:12"}, {"start": "00:02"}],
                     "description": "Tapping Save has no effect.", "expected": "The profile saves.",
                     "actual": "Nothing happens.", "repro_steps": ["Open Profile", "Tap Save"],
                     "on_screen_text": ["Save"], "narration": ["this should have saved"],
                     "suggested_fix": "The Save button's onPress handler"},
                    {"title": "Phantom error toast", "severity": "medium", "category": "error",
                     "confidence": "low", "occurrences": [{"start": "00:05"}], "description": "An error flashed."},
                    {"title": "", "severity": "low", "occurrences": [{"start": "00:01"}]},
                ],
                "open_questions": ["Is the empty avatar intended?"],
            }
        elif stage == "verify":
            issue = json.loads(prompt.split("REPORTED PROBLEM\n", 1)[1].split("\n\nWatch the clip", 1)[0])
            s = video["start"]
            data = {"status": "refuted" if issue["title"] in self.refute else "confirmed",
                    "reason": "scripted verdict", "start": fmt(s + 6), "end": "", "evidence_t": fmt(s + 7),
                    "on_screen_text": ["Saving…"], "description": "", "severity": issue["severity"]}
        elif stage == "locate":
            data = {"visible": True, "box_2d": [100, 200, 300, 600]}
        else:
            raise AssertionError(f"unexpected stage {stage}")
        record = {"label": label, "stage": stage, "model": model, "tokens_in": 1000, "tokens_out": 100,
                  "seconds": 0.01, "cost_usd": 0.001}
        with self._lock:
            self.calls.append(record)
        return data, record
