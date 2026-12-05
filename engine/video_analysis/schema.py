"""Data shapes: what the model returns at each pass, and the result the UI reads.

The model-facing classes are lenient on input: every field has a default, unknown enum values
are mapped to the nearest allowed one, and lenient() drops a malformed list item instead of
failing the whole reply.
"""
from __future__ import annotations

import typing
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

SEVERITIES = ("critical", "major", "minor", "info")
CATEGORIES = ("visual", "layout", "state", "error", "ux", "perf", "a11y", "copy")
CONFIDENCES = ("high", "medium", "low")
EVENT_KINDS = ("action", "navigation", "state", "loading", "message", "other")
OUTCOMES = ("completed", "failed", "abandoned", "unclear")
VERDICTS = ("confirmed", "refuted", "uncertain")

Severity = Literal["critical", "major", "minor", "info"]
Category = Literal["visual", "layout", "state", "error", "ux", "perf", "a11y", "copy"]
Confidence = Literal["high", "medium", "low"]
EventKind = Literal["action", "navigation", "state", "loading", "message", "other"]
Outcome = Literal["completed", "failed", "abandoned", "unclear"]
VerdictStatus = Literal["confirmed", "refuted", "uncertain"]

_SEVERITY_ALIASES = {"blocker": "critical", "high": "major", "serious": "major", "medium": "minor",
                     "moderate": "minor", "low": "info", "cosmetic": "info", "trivial": "info",
                     "polish": "info", "informational": "info"}
_CATEGORY_ALIASES = {
    "functional": "state", "bug": "state", "broken": "state", "unresponsive": "state", "behavior": "state",
    "interaction": "state", "data": "state", "bad_data": "state", "wrong_data": "state",
    "empty_state": "state", "crash": "error", "permission": "error", "offline": "error",
    "network": "error", "errors": "error", "ui": "visual", "rendering": "visual", "design": "visual",
    "theme": "visual", "responsive": "layout", "overflow": "layout", "alignment": "layout",
    "ux_friction": "ux", "usability": "ux", "flow": "ux", "performance": "perf", "loading": "perf",
    "slow": "perf", "jank": "perf", "accessibility": "a11y", "content": "copy", "text": "copy",
    "typo": "copy",
}
_KIND_ALIASES = {"tap": "action", "click": "action", "type": "action", "typing": "action", "input": "action",
                 "scroll": "action", "gesture": "action", "nav": "navigation", "screen": "navigation",
                 "toast": "message", "alert": "message", "error": "message", "dialog": "message"}


def coerce(value, allowed: tuple[str, ...], aliases: dict | None = None, default: str | None = None):
    v = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    v = (aliases or {}).get(v, v)
    return v if v in allowed else default


def _as_list(value):
    if value is None or value == "":
        return []
    if isinstance(value, (str, int, float)):
        return [str(value)]
    return value


def _norm(*fields: str, allowed: tuple[str, ...], aliases: dict | None = None, default: str):
    """A before-validator mapping free-form values onto an enum."""
    return field_validator(*fields, mode="before")(
        classmethod(lambda cls, v: coerce(v, allowed, aliases, default)))


def _listify(*fields: str):
    """A before-validator turning a bare string into a one-item list."""
    return field_validator(*fields, mode="before")(classmethod(lambda cls, v: _as_list(v)))


class _LLM(BaseModel):
    """Base for model replies: tolerate nulls, numbers where strings belong, and extra keys."""
    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)

    @model_validator(mode="before")
    @classmethod
    def _drop_nulls(cls, data):
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if v is not None}
        return data


# ---- pass 1: one clip ---------------------------------------------------------------------

class LogEvent(_LLM):
    t: str = Field("", description="time, as MM:SS of the full recording (H:MM:SS past an hour)")
    t_end: str = Field("", description="end time if it lasted; otherwise empty")
    kind: EventKind = Field("other", description="action, navigation, state, loading, message or other")
    screen: str = Field("", description="screen, page, panel or dialog, named as the app names it")
    text: str = Field("", description="what happened; quote typed text and on-screen messages exactly")

    _kind = _norm("kind", allowed=EVENT_KINDS, aliases=_KIND_ALIASES, default="other")


class LogObservation(_LLM):
    t: str = Field("", description="when it first shows in this clip, MM:SS of the full recording")
    t_end: str = Field("", description="when it ended, if it did")
    screen: str = Field("", description="screen, page, panel or dialog")
    title: str = Field("", description="short and specific")
    evidence: str = Field("", description="exact on-screen text in double quotes, or a precise "
                                          "description of what is visible and where on screen")
    narration: str = Field("", description="the narrator's words about it, verbatim; empty if none")
    category: Category = Field("state")
    severity: Severity = Field("minor")
    confidence: Confidence = Field("medium")

    _category = _norm("category", allowed=CATEGORIES, aliases=_CATEGORY_ALIASES, default="state")
    _severity = _norm("severity", allowed=SEVERITIES, aliases=_SEVERITY_ALIASES, default="minor")
    _confidence = _norm("confidence", allowed=CONFIDENCES, default="medium")


class LogSpeech(_LLM):
    t: str = Field("", description="start, MM:SS of the full recording")
    t_end: str = Field("", description="end, MM:SS of the full recording")
    text: str = Field("", description="the narrator's words, verbatim")


class ChunkLog(_LLM):
    device_observed: str = Field("", description="device, OS, browser or emulator you can see")
    events: list[LogEvent] = Field(default_factory=list)
    observations: list[LogObservation] = Field(default_factory=list)
    speech: list[LogSpeech] = Field(default_factory=list)


# ---- pass 2: merge ------------------------------------------------------------------------

class SynthOccurrence(_LLM):
    start: str = Field("", description="MM:SS of the full recording")
    end: str = Field("", description="MM:SS, if it lasted")
    note: str = Field("", description="what differs at this occurrence, if anything")


class SynthIssue(_LLM):
    title: str = ""
    screen: str = ""
    occurrences: list[SynthOccurrence] = Field(default_factory=list)
    description: str = ""
    expected: str = ""
    actual: str = ""
    repro_steps: list[str] = Field(default_factory=list)
    on_screen_text: list[str] = Field(default_factory=list)
    narration: list[str] = Field(default_factory=list)
    suggested_fix: str = ""
    category: Category = "state"
    severity: Severity = "minor"
    confidence: Confidence = "medium"

    _category = _norm("category", allowed=CATEGORIES, aliases=_CATEGORY_ALIASES, default="state")
    _severity = _norm("severity", allowed=SEVERITIES, aliases=_SEVERITY_ALIASES, default="minor")
    _confidence = _norm("confidence", allowed=CONFIDENCES, default="medium")
    _lists = _listify("repro_steps", "on_screen_text", "narration")


class SynthFlow(_LLM):
    name: str = ""
    start: str = ""
    end: str = ""
    outcome: Outcome = "unclear"
    note: str = ""

    _outcome = _norm("outcome", allowed=OUTCOMES, default="unclear",
                     aliases={"success": "completed", "done": "completed", "error": "failed",
                              "gave_up": "abandoned"})


class Synthesis(_LLM):
    summary: str = ""
    device_observed: str = ""
    flows: list[SynthFlow] = Field(default_factory=list)
    issues: list[SynthIssue] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)

    _lists = _listify("open_questions")


# ---- pass 3: verify one issue -------------------------------------------------------------

class Verdict(_LLM):
    status: VerdictStatus = Field("uncertain", description="confirmed, refuted or uncertain")
    reason: str = Field("", description="one or two sentences on what the clip shows")
    start: str = Field("", description="when the problem starts, MM:SS of the full recording")
    end: str = Field("", description="when it ends, if it does")
    evidence_t: str = Field("", description="the single best moment for a screenshot of the problem")
    on_screen_text: list[str] = Field(default_factory=list)
    description: str = Field("", description="a corrected one-sentence description")
    severity: Severity = "minor"

    _status = _norm("status", allowed=VERDICTS, default="uncertain",
                    aliases={"confirm": "confirmed", "verified": "confirmed", "rejected": "refuted",
                             "false_positive": "refuted", "unclear": "uncertain"})
    _severity = _norm("severity", allowed=SEVERITIES, aliases=_SEVERITY_ALIASES, default="minor")
    _lists = _listify("on_screen_text")


# ---- pass 4: where on screen ---------------------------------------------------------------

class Located(_LLM):
    visible: bool = Field(False, description="true if the problem can be seen in this screenshot")
    box_2d: list[int] = Field(default_factory=list,
                              description="[ymin, xmin, ymax, xmax] around the problem, each 0-1000")


# ---- the result the UI reads (EngineResult in contract/pipeline.ts mirrors this) ---------

class AudioInfo(BaseModel):
    present: bool
    silent: bool
    peak_db: float | None = None
    used: bool = False              # the narration was heard and used (present, not silent, not switched off)


class VideoInfo(BaseModel):
    name: str
    path: str
    size_bytes: int
    duration_s: float
    width: int
    height: int
    fps: float
    orientation: Literal["portrait", "landscape", "square"]
    audio: AudioInfo
    range_s: tuple[float, float]


class DeviceInfo(BaseModel):
    type: Literal["mobile", "tablet", "desktop"]
    source: Literal["auto", "user"]
    reason: str
    observed: str = ""


class Occurrence(BaseModel):
    start_s: float
    end_s: float | None = None
    note: str = ""


class Evidence(BaseModel):
    on_screen_text: list[str] = Field(default_factory=list)
    narration: list[str] = Field(default_factory=list)
    frame: str | None = None        # path relative to the job folder, e.g. evidence/ISS-01.jpg
    frame_t: float | None = None


class Region(BaseModel):
    """Where on screen, as fractions of the frame (0-1): the UI draws it over the video."""
    x: float
    y: float
    w: float
    h: float


class Verification(BaseModel):
    status: Literal["confirmed", "refuted", "uncertain", "skipped", "failed"] = "skipped"
    reason: str = ""


class Issue(BaseModel):
    id: str = ""
    title: str
    severity: Severity
    category: Category
    confidence: Confidence
    screen: str = ""
    start_s: float | None = None
    end_s: float | None = None
    occurrences: list[Occurrence] = Field(default_factory=list)
    description: str = ""
    expected: str = ""
    actual: str = ""
    repro_steps: list[str] = Field(default_factory=list)
    evidence: Evidence = Field(default_factory=Evidence)
    region: Region | None = None
    suggested_fix: str = ""
    verification: Verification = Field(default_factory=Verification)
    speech_refs: list[str] = Field(default_factory=list)   # ids of the SpeechSegments said during or about it


class Flow(BaseModel):
    name: str
    start_s: float | None = None
    end_s: float | None = None
    outcome: Outcome = "unclear"
    note: str = ""


class TimelineEvent(BaseModel):
    t_s: float
    end_s: float | None = None
    kind: EventKind = "other"
    screen: str = ""
    text: str = ""


class SpeechSegment(BaseModel):
    id: str = ""                    # SEG-01, in time order; issues cite these in speech_refs
    start_s: float
    end_s: float | None = None
    text: str


class StageUsage(BaseModel):
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


class Usage(BaseModel):
    model: str
    verify_model: str | None = None
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0            # wall time of the whole run
    upload_reused: bool = False
    cached_steps: int = 0           # clips, merges and checks reused from an earlier run
    by_stage: dict[str, StageUsage] = Field(default_factory=dict)


class RunSettings(BaseModel):
    depth: str
    device: str
    focus: list[str]
    context: str
    start_s: float
    end_s: float
    model: str
    fps: float
    verify: bool
    verify_model: str | None = None
    verify_fps: float | None = None
    clips: int
    narration: bool = True


class Result(BaseModel):
    schema_version: str = "1"
    job_id: str = ""
    created_at: str
    video: VideoInfo
    device: DeviceInfo
    settings: RunSettings
    summary: str = ""
    counts: dict[str, int] = Field(default_factory=dict)
    flows: list[Flow] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    dismissed: list[Issue] = Field(default_factory=list)
    timeline: list[TimelineEvent] = Field(default_factory=list)
    speech: list[SpeechSegment] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    usage: Usage


# ---- helpers -------------------------------------------------------------------------------

_SCHEMA_KEYS = {"type", "items", "enum", "description", "anyOf", "minItems", "maxItems",
                "minimum", "maximum", "format"}


def gemini_schema(model: type[BaseModel]) -> dict:
    """The model's JSON schema with $refs inlined, titles and defaults dropped, every field required."""
    raw = model.model_json_schema()
    defs = raw.get("$defs", {})

    def inline(node):
        if isinstance(node, list):
            return [inline(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return inline(defs[node["$ref"].rsplit("/", 1)[-1]])
        out = {k: inline(v) for k, v in node.items() if k in _SCHEMA_KEYS}
        if "properties" in node:
            out["properties"] = {name: inline(sub) for name, sub in node["properties"].items()}
            out["required"] = list(node["properties"])
        return out

    return inline(raw)


def _item_model(annotation) -> type[BaseModel] | None:
    if typing.get_origin(annotation) is list:
        (arg,) = typing.get_args(annotation) or (None,)
        if isinstance(arg, type) and issubclass(arg, BaseModel):
            return arg
    return None


def lenient(model_cls: type[BaseModel], data) -> BaseModel:
    """Validate a model reply, dropping bad list items and bad fields rather than failing."""
    try:
        return model_cls.model_validate(data)
    except ValidationError:
        pass
    if not isinstance(data, dict):
        return model_cls()
    clean = {}
    for name, field in model_cls.model_fields.items():
        if name not in data:
            continue
        value = data[name]
        item_cls = _item_model(field.annotation)
        if item_cls is not None and isinstance(value, list):
            items = []
            for item in value:
                try:
                    items.append(lenient(item_cls, item) if isinstance(item, dict) else item_cls.model_validate(item))
                except ValidationError:
                    continue
            clean[name] = items
            continue
        try:
            model_cls.model_validate({name: value})
        except ValidationError:
            continue
        clean[name] = value
    return model_cls.model_validate(clean)
