"""What the UI lets you choose, and how a choice becomes a concrete run."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import DEFAULT_DEPTH, PRESETS, SHORT_VIDEO_S
from .probe import guess_device
from .timecode import to_seconds

Depth = Literal["fast", "balanced", "thorough"]
Device = Literal["auto", "mobile", "tablet", "desktop"]
FocusArea = Literal["visual", "layout", "state", "error", "ux", "perf", "a11y", "copy"]

# The same ids label each issue's category. The UI's seven areas plus "error".
FOCUS = {
    "visual": ("Visual bugs", "Rendering glitches, broken images or icons, z-index, unreadable theme colors"),
    "layout": ("Layout / responsive", "Overflow, clipping, misalignment, breakpoints, content under system UI"),
    "state": ("Interaction / state", "Controls that do nothing, wrong or stale state and data, flicker"),
    "error": ("Errors & crashes", "Error messages, failed requests, permission denials, crashes, blank screens"),
    "ux": ("UX friction", "Confusing flows, unclear controls, missing feedback, dead ends, extra steps"),
    "perf": ("Performance", "Slow loads, endless spinners, jank, layout shift, late responses to input"),
    "a11y": ("Accessibility", "Contrast, text and target size, focus visibility"),
    "copy": ("Copy / text", "Typos, truncation, placeholder or debug text, wrong units or formats"),
}


class Settings(BaseModel):
    """Everything a run can be told. Only depth, device and context are meant for the main UI."""
    model_config = ConfigDict(extra="forbid")

    depth: Depth = DEFAULT_DEPTH
    device: Device = "auto"
    focus: list[FocusArea] = Field(default_factory=lambda: list(FOCUS))
    context: str = Field("", max_length=4000)
    start: float | None = Field(None, ge=0, description="seconds, or MM:SS")
    end: float | None = Field(None, gt=0, description="seconds, or MM:SS")
    model: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9.\-]{2,63}$")
    fps: float | None = Field(None, gt=0, le=10)
    verify: bool | None = None
    narration: bool = Field(True, description="use the narrator's words when the recording has audio; false analyzes the picture alone")

    @field_validator("start", "end", mode="before")
    @classmethod
    def _timecode(cls, v):
        if v is None or v == "":
            return None
        if isinstance(v, (int, float)):
            return v
        seconds = to_seconds(v)
        if seconds is None:
            raise ValueError("use seconds or MM:SS")
        return seconds

    @model_validator(mode="after")
    def _check(self):
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("end must be after start")
        if not self.focus:
            self.focus = list(FOCUS)
        return self


@dataclass
class Resolved:
    """A run's settings with every default filled in for one specific video."""
    depth: str
    device: str
    device_source: str
    device_reason: str
    focus: list[str]
    context: str
    start_s: float
    end_s: float
    duration_s: float
    model: str
    fps: float
    verify: bool
    verify_model: str
    verify_fps: float
    media_resolution: str = "high"
    narration: bool = True
    notes: list[str] = field(default_factory=list)


def resolve(s: Settings, info: dict) -> Resolved:
    preset = PRESETS[s.depth]
    duration = float(info["duration_s"])
    start = min(max(0.0, s.start or 0.0), duration)
    end = min(duration, s.end) if s.end else duration
    if end - start < 1:
        raise ValueError(f"nothing to analyze between {start:.0f}s and {end:.0f}s")
    if s.device == "auto":
        guess = guess_device(info["width"], info["height"])
        device, source, reason = guess["type"], "auto", guess["reason"]
    else:
        device, source, reason = s.device, "user", "chosen in settings"
    model = s.model or preset.model
    return Resolved(
        depth=s.depth, device=device, device_source=source, device_reason=reason,
        focus=list(s.focus), context=s.context.strip(),
        start_s=round(start, 3), end_s=round(end, 3), duration_s=duration,
        model=model,
        fps=s.fps or (preset.fps_short if end - start <= SHORT_VIDEO_S else preset.fps_long),
        verify=preset.verify if s.verify is None else s.verify,
        verify_model=(preset.verify_model or model) if s.model is None else s.model,
        verify_fps=preset.verify_fps,
        narration=s.narration,
    )
