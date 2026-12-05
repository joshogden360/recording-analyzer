"""The three prompts: watch a clip, merge the logs into issues, double-check one issue."""
from __future__ import annotations

import json

from .settings import FOCUS
from .timecode import fmt, label

VERSION = "2"

CHECKS = [
    "error, warning and status messages, quoted exactly; crashes; blank, white or frozen screens",
    "controls that do not respond: the user taps or clicks again, retries, or gives up",
    "wrong, missing or placeholder data: NaN, undefined, null, $0, empty lists that should have "
    "items, counts that disagree between screens, stale values that do not update",
    "layout and rendering defects: overlap, clipping, cut-off or overflowing text, misalignment, "
    "broken images or icons, unreadable theme colors, flicker, content jumping as it loads",
    "slow or stuck loading, spinners that never end, janky scrolling or animation, input that "
    "responds late",
    "UX friction: the user hesitates, hunts for a control, backtracks, repeats a step, or sounds "
    "confused or annoyed",
    "content problems: typos, debug or placeholder text, wrong units or formats, inconsistent names",
    "visible accessibility problems: low contrast, tiny text or touch targets, no visible focus",
]

DEVICE_CHECKS = {
    "mobile": "this is a phone, so taps are often invisible: infer them from pressed states, the "
              "keyboard opening and navigation. Also look for content under the status bar, notch, "
              "home indicator or keyboard; inputs the keyboard covers; targets too small or too close "
              "together; text truncated on the narrow screen; sideways scrolling; swipe, back or "
              "pull-to-refresh gestures that fail; sheets and dialogs that will not dismiss",
    "tablet": "this is a tablet: look for layouts that only stretch the phone design or leave large "
              "empty areas, breakage after rotation, controls that need hover with no touch "
              "equivalent, and split-view, keyboard or pointer problems",
    "desktop": "this is a desktop app or website: look for missing hover and focus states, keyboard "
               "navigation problems, layout breaking at the window size shown, scroll areas that clip "
               "or trap content, menus, popovers and tooltips cut off or misplaced, double "
               "submissions, and console or network errors when devtools are open",
}


SEVERITY_GUIDE = ("critical = crash, data loss or the task is blocked; major = a main feature fails or shows "
                  "wrong results; minor = it works but needs a workaround or clearly hurts the experience; "
                  "info = cosmetic, or worth knowing.")

CATEGORY_GUIDE = ("state = controls that do nothing, wrong or stale state or data; error = error messages, "
                  "failed requests, permission denials, crashes, blank screens; visual = rendering glitches, "
                  "broken images or icons, z-index, unreadable colors, flicker; layout = overflow, clipping, "
                  "misalignment, breakpoints, content under system UI or the keyboard; ux = confusing flows, "
                  "unclear controls, missing feedback, dead ends; perf = slow loads, spinners, jank, layout shift, "
                  "late responses; a11y = contrast, text or target size, focus; copy = typos, truncation, "
                  "placeholder or debug text, wrong formats.")


def device_line(r) -> str:
    how = "chosen by the developer" if r.device_source == "user" else f"guessed from the frame: {r.device_reason}"
    return f"{r.device} ({how})"


def _context(r) -> str:
    if not r.context:
        return ""
    return ("\nDEVELOPER'S NOTES. Trust these over your own guesses about what the app is and what "
            "was being tested:\n" + r.context + "\n")


def _checklist(r) -> str:
    lines = [f"   - {c}" for c in CHECKS]
    lines.append(f"   - {DEVICE_CHECKS[r.device]}")
    if set(r.focus) != set(FOCUS):
        wanted = "; ".join(f"{FOCUS[f][0].lower()} ({FOCUS[f][1].lower()})" for f in r.focus)
        lines.append(f"   The developer asked for special attention to: {wanted}. Still log everything "
                     f"else you see.")
    return "\n".join(lines)


CLIP = """You are a senior QA engineer and UX reviewer. A developer recorded their screen while testing and debugging their own app. Your log goes straight to that developer, so be precise, specific and exhaustive.

RECORDING
- Device: {device}
- This clip runs from {start} to {end} of a {total} recording. Give every time as {tc} of the FULL recording, exactly as the clip's own timestamps show it.
- Audio: {audio}
{context}
LOG THREE THINGS, each in time order.

1. events: every user action and every change of screen or state. Taps and clicks (name the control), typing (quote the text), scrolling, gestures, navigation, dialogs and sheets opening or closing, loading that starts and when it finishes, toasts, alerts and banners.

2. observations: every problem you can see or hear. A missed problem costs the developer far more than a duplicate, so when in doubt, log it. Log each distinct symptom separately: an error message and the button that then does nothing are two observations. Look for:
{checklist}
   For a problem already on screen when the clip starts and still there, log it once, at the first time you see it in this clip.
   Severity: {severity_guide}
   Category: {category_guide}

3. speech: {speech}

RULES
- Report only what this clip shows. When you infer something you cannot see, say so in the evidence and set confidence to low.
- Evidence is the exact on-screen text in double quotes, or a precise description of what is visible and where on screen.
- Ignore the recording tool, webcam overlays, the operating system's taskbar or dock, and other apps on screen unless they interfere with the app under test."""


def clip_prompt(r, start: float, end: float, silent: bool) -> str:
    if silent:
        audio = "silent. There is no narration; judge from the picture alone."
        speech = "the audio is silent, so return an empty list. Do not invent quotes."
    else:
        audio = ("the developer may narrate what they are doing and what they expect. Their words are "
                 "evidence: an expectation they state that the app does not meet is a problem.")
        speech = ("transcribe the narrator verbatim, one entry per sentence or short passage, with start "
                  "and end times. Skip silence and app sounds.")
    return CLIP.format(device=device_line(r), start=fmt(start), end=fmt(end), total=fmt(r.duration_s),
                       tc=label(r.duration_s), audio=audio, context=_context(r), checklist=_checklist(r),
                       speech=speech, severity_guide=SEVERITY_GUIDE, category_guide=CATEGORY_GUIDE)


MERGE = """You are writing the issue report for a developer who recorded a {total} screen recording while testing their app ({device}).{scope} A video model watched it in {n_clips} clip(s) and logged the events, the problems it saw or heard (observations) and the narration (speech). The logs are below.
{context}
Write the report.

summary: 3 to 6 sentences: what the session covered, what works, what is broken, and the overall state of the app.
device_observed: the device, OS, browser or emulator the logs point to.
flows: the tasks the user attempted, in order, with start and end times and whether each completed, failed, was abandoned or is unclear.
issues: one entry per DISTINCT problem.
- Merge only repeats of the same symptom in the same place, and list every occurrence with its time. Never fold a different symptom into a related issue, even on the same screen: an error message and the dead button behind it are two issues.
- The logs hold {n_obs} observations. Expect well over half that many issues once exact repeats are merged. Keep the low-severity and UX-friction ones; the developer wants them.
- title: short and specific ("Save does nothing on Edit Profile"), never generic ("Button issue").
- expected and actual: what should have happened, and what did.
- repro_steps: concrete steps from the events log that lead to the problem, starting from a screen the developer will recognize.
- on_screen_text and narration: exact quotes from the logs.
- suggested_fix: one line on where to look or what to change. Say "unknown" rather than guess.
- confidence: high when the logs show it plainly, low when it rests on inference.
- severity: {severity_guide}
- category: {category_guide}
- Times are {tc} of the full recording. Order issues by severity, then by first occurrence.
open_questions: things the developer should confirm because the recording cannot tell, such as whether a value is intended.
Use only what the logs show.{silent_note}

LOGS (JSON, one object per clip):
{logs}"""


def merge_prompt(r, logs: list[dict], n_obs: int, silent: bool) -> str:
    scope = ""
    if r.start_s > 0 or r.end_s < r.duration_s - 1:
        scope = f" Only {fmt(r.start_s)} to {fmt(r.end_s)} was analyzed."
    silent_note = ("\nThe recording has no narration, so leave narration empty and do not invent quotes."
                   if silent else "")
    return MERGE.format(total=fmt(r.duration_s), device=device_line(r), scope=scope, n_clips=len(logs),
                        context=_context(r), n_obs=n_obs, tc=label(r.duration_s), silent_note=silent_note,
                        severity_guide=SEVERITY_GUIDE, category_guide=CATEGORY_GUIDE,
                        logs=json.dumps(logs, ensure_ascii=False, separators=(",", ":")))


CHECK = """You are double-checking one problem that a video model reported in a screen recording of an app ({device}). This clip runs from {start} to {end} of the recording. Give times as {tc} of the full recording.
{context}
REPORTED PROBLEM
{issue}

Watch the clip and decide:
- confirmed: the problem is visible or audible here as described, or with the corrections you give below;
- refuted: the clip shows it is not a problem: the action worked, the screen was misread, or it is plainly intended behavior. A delay with no feedback is still a problem;
- uncertain: this clip cannot settle it.
Then give the problem's start and end, the single best moment for a screenshot that shows it (evidence_t), the exact on-screen text involved, a corrected one-sentence description, and the severity (keep it unless the clip clearly shows otherwise)."""


def check_prompt(r, issue: dict, start: float, end: float) -> str:
    return CHECK.format(device=device_line(r), start=fmt(start), end=fmt(end), tc=label(r.duration_s),
                        context=_context(r), issue=json.dumps(issue, ensure_ascii=False, indent=1))


LOCATE = """This screenshot comes from a screen recording of an app ({device}). A reviewer reported this problem at this moment:

{title}
{description}{texts}

Find the part of the screen a developer should look at for this problem: the control, message, element or area that shows it. Set visible to false if this screenshot does not show it (for example, a delay, or something that happened earlier). box_2d is [ymin, xmin, ymax, xmax], each from 0 to 1000 across the image."""


def locate_prompt(r, title: str, description: str, on_screen_text: list[str]) -> str:
    texts = ("\nOn-screen text involved: " + "; ".join(f'"{t}"' for t in on_screen_text)) if on_screen_text else ""
    return LOCATE.format(device=device_line(r), title=title, description=description, texts=texts)
