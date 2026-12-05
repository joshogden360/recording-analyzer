"""One analysis run: probe, upload, watch in clips, merge into issues, re-watch each, screenshot, report.

Every model reply is stored in the output folder under a key made of the model, settings and
prompt, so re-running after a failure, or with only later settings changed, reuses what is done.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import config, prompts
from .errors import Cancelled, LLMError
from .evidence import grab_frame
from .models import locate_model
from .plan import CHECK_WORKERS, CLIP_WORKERS, OVERLAP_S, UPLOAD_MB_PER_S, clip_plan
from .probe import SILENT_PEAK_DB, audio_levels, ensure_uploadable, probe
from .speechtime import refine as refine_speech, voiced_intervals
from .report import render_markdown
from .schema import (SEVERITIES, AudioInfo, ChunkLog, DeviceInfo, Evidence, Flow, Issue, Located, Occurrence,
                     Region, Result, RunSettings, SpeechSegment, StageUsage, Synthesis, TimelineEvent, Usage,
                     Verdict, Verification, VideoInfo, gemini_schema, lenient)
from .settings import Resolved, Settings, resolve
from .timecode import fmt, to_seconds

SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}
ProgressFn = Callable[[str, float, str], None]


@dataclass
class _Run:
    llm: object
    r: Resolved
    info: dict
    video: Path
    out: Path
    silent: bool
    clips: list[tuple[float, float]]
    on_progress: ProgressFn | None = None
    cancel: object = None
    file_ref: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    cached_steps: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def progress(self, stage: str, pct: float, message: str) -> None:
        if self.on_progress:
            self.on_progress(stage, round(min(max(pct, 0.0), 1.0), 3), message)

    def check(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled()

    def cached(self, path: Path, key_parts: list, call: Callable[[], dict]) -> dict:
        """Reuse a stored reply when the same model, settings and prompt already ran here."""
        key = hashlib.sha256(json.dumps(key_parts, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if stored.get("key") == key:
                with self.lock:
                    self.cached_steps += 1
                return stored["data"]
        except (OSError, ValueError):
            pass
        data = call()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"key": key, "data": data}, indent=1, ensure_ascii=False), encoding="utf-8")
        return data


def analyze(video: str | Path, settings: Settings, out_dir: str | Path, *, llm=None,
            on_progress: ProgressFn | None = None, cancel=None, job_id: str = "") -> dict:
    """Analyze one recording into out_dir (result.json, report.md, evidence/). Returns the result."""
    started = time.time()
    video, out = Path(video), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if on_progress:
        on_progress("probe", 0.01, "Reading the video")

    info = probe(video)
    r = resolve(settings, info)
    levels = (audio_levels(video, r.start_s, r.end_s) if info["has_audio"]
              else {"peak_db": None, "mean_db": None})
    audible = levels["peak_db"] is not None and levels["peak_db"] > SILENT_PEAK_DB
    silent = not audible or not r.narration
    clips = clip_plan(r.start_s, r.end_s, r.fps, r.media_resolution, has_audio=not silent)
    if llm is None:
        from .llm import GeminiLLM
        llm = GeminiLLM(config.api_key(), calls_log=out / "calls.jsonl")
    run = _Run(llm=llm, r=r, info=info, video=video, out=out, silent=silent, clips=clips,
               on_progress=on_progress, cancel=cancel)
    if not info["has_audio"]:
        run.warnings.append("The video has no audio track, so there was no narration to use.")
    elif not r.narration:
        run.warnings.append("Narration was switched off for this run, so the audio was not used.")
        run.video = video = _without_audio(video, out)
    elif silent:
        run.warnings.append(f"The audio track is silent (peak {levels['peak_db']:.0f} dB), so there was no "
                            f"narration to use. Check the recorder's microphone before the next recording.")
    _write(out / "plan.json", {"settings": asdict(r), "clips": clips, "silent": silent, "audio": levels,
                               "video": info})

    run.check()
    source, mime = ensure_uploadable(video, info, out)
    run.video = source   # a remuxed copy has the index that a streamed recording lacks, for quick screenshots
    mb = source.stat().st_size / 1e6
    run.progress("upload", 0.03, f"Uploading {mb:.0f} MB to Gemini (about "
                                 f"{max(1, round(mb / UPLOAD_MB_PER_S / 60))} min)")
    run.file_ref = llm.upload(source, mime, cancel=cancel)

    logs = _watch(run)
    synthesis = _merge(run, logs)
    kept, dismissed = _verify(run, _issues(run, synthesis))
    _number(kept, "ISS")
    _number(dismissed, "DIS")
    _screenshots(run, kept + dismissed)
    _locate(run, kept)
    timeline, speech = _timeline(run, logs)
    if speech and levels["peak_db"] is not None:
        refine_speech(speech, voiced_intervals(run.video, r.start_s, r.end_s, levels["peak_db"]))
    _link_speech(kept + dismissed, speech)

    run.progress("report", 0.98, "Writing the report")
    usage = _usage(run, started)
    observed = synthesis["device_observed"] or next((l["device_observed"] for l in logs if l), "")
    w, h = info["width"], info["height"]
    result = Result(
        job_id=job_id,
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        video=VideoInfo(
            name=info["name"], path=info["path"], size_bytes=info["size_bytes"], duration_s=info["duration_s"],
            width=w, height=h, fps=info["fps"],
            orientation="portrait" if h > w * 1.05 else "landscape" if w > h * 1.05 else "square",
            audio=AudioInfo(present=info["has_audio"], silent=not audible, peak_db=levels["peak_db"],
                            used=info["has_audio"] and audible and r.narration),
            range_s=(r.start_s, r.end_s)),
        device=DeviceInfo(type=r.device, source=r.device_source, reason=r.device_reason, observed=observed),
        settings=RunSettings(depth=r.depth, device=r.device, focus=r.focus, context=r.context,
                             start_s=r.start_s, end_s=r.end_s, model=r.model, fps=r.fps, verify=r.verify,
                             verify_model=r.verify_model if r.verify else None,
                             verify_fps=r.verify_fps if r.verify else None, clips=len(clips),
                             narration=r.narration),
        summary=synthesis["summary"],
        counts={s: sum(1 for i in kept if i.severity == s) for s in SEVERITIES},
        flows=[Flow(name=f["name"], start_s=to_seconds(f["start"]), end_s=to_seconds(f["end"]),
                    outcome=f["outcome"], note=f["note"]) for f in synthesis["flows"] if f["name"].strip()],
        issues=kept,
        dismissed=dismissed,
        timeline=timeline,
        speech=speech,
        open_questions=[q for q in synthesis["open_questions"] if q.strip()],
        warnings=run.warnings,
        usage=usage,
    )
    data = result.model_dump(mode="json")
    _write(out / "result.json", data)
    (out / "report.md").write_text(render_markdown(data), encoding="utf-8")
    if not config.KEEP_UPLOADS and hasattr(llm, "delete"):
        llm.delete(run.file_ref)
    run.progress("done", 1.0, f"Found {len(kept)} issue{'s' if len(kept) != 1 else ''}")
    return data


# ---- pass 1: watch every clip -----------------------------------------------------------------

def _watch(run: _Run) -> list[dict | None]:
    n = len(run.clips)
    schema = gemini_schema(ChunkLog)
    run.progress("watch", 0.15, f"Watching the video in {n} clip{'s' if n != 1 else ''}")

    def one(i: int) -> dict:
        run.check()
        s, e = run.clips[i]
        prompt = prompts.clip_prompt(run.r, s, e, run.silent)

        def call() -> dict:
            raw, _ = run.llm.generate(
                run.r.model, [run.llm.video_part(run.file_ref, s, e, run.r.fps), prompt], schema=schema,
                label=f"clip {i + 1}/{n} {fmt(s)}-{fmt(e)}", stage="watch",
                media_resolution=run.r.media_resolution, cancel=run.cancel)
            return _absolute_times(lenient(ChunkLog, raw).model_dump(), s, e)

        return run.cached(run.out / "clips" / f"clip_{i + 1:02d}.json",
                          ["clip", prompts.VERSION, run.r.model, run.r.fps, run.r.media_resolution, s, e, prompt],
                          call)

    logs: list[dict | None] = [None] * n
    done = 0
    with ThreadPoolExecutor(max_workers=min(CLIP_WORKERS, n)) as pool:
        futures = {pool.submit(one, i): i for i in range(n)}
        for fut in as_completed(futures):
            i = futures[fut]
            try:
                logs[i] = fut.result()
            except LLMError as exc:
                s, e = run.clips[i]
                run.warnings.append(f"Clip {fmt(s)}–{fmt(e)} could not be analyzed: {exc}")
            done += 1
            run.progress("watch", 0.15 + 0.55 * done / n, f"Watched {done} of {n} clips")
    if not any(logs):
        raise LLMError("No clip could be analyzed. " + " ".join(run.warnings[-2:]))
    return logs


def _absolute_times(log: dict, start: float, end: float) -> dict:
    """Shift clip-relative times to recording times, for the rare reply that ignored the instruction."""
    slots = [(item, k) for key in ("events", "observations", "speech") for item in log[key] for k in ("t", "t_end")]
    times = [t for t in (to_seconds(item[k]) for item, k in slots) if t is not None]
    if times and start > 30 and max(times) < start - 1 and max(times) <= (end - start) + 2:
        for item, k in slots:
            t = to_seconds(item[k])
            if t is not None:
                item[k] = fmt(t + start)
        log["times_shifted"] = True
    return log


# ---- pass 2: merge the logs into issues -------------------------------------------------------

def _compact(items: list[dict]) -> list[dict]:
    return [{k: v for k, v in item.items() if v not in ("", [], None)} for item in items]


def _merge(run: _Run, logs: list[dict | None]) -> dict:
    payload = [{"clip": f"{fmt(s)}-{fmt(e)}", "device_observed": log["device_observed"],
                "events": _compact(log["events"]), "observations": _compact(log["observations"]),
                "speech": _compact(log["speech"])}
               for (s, e), log in zip(run.clips, logs) if log is not None]
    n_obs = sum(len(p["observations"]) for p in payload)
    prompt = prompts.merge_prompt(run.r, payload, n_obs, run.silent)
    run.check()
    run.progress("merge", 0.72, f"Merging {n_obs} observations into distinct issues")

    def call() -> dict:
        raw, _ = run.llm.generate(run.r.model, [prompt], schema=gemini_schema(Synthesis), label="merge",
                                  stage="merge", max_output_tokens=65536, cancel=run.cancel)
        return lenient(Synthesis, raw).model_dump()

    return run.cached(run.out / "merge.json", ["merge", prompts.VERSION, run.r.model, prompt], call)


def _unique(values: list[str]) -> list[str]:
    seen, out = set(), []
    for v in values:
        v = str(v).strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


def _issues(run: _Run, synthesis: dict) -> list[Issue]:
    lo, hi = run.r.start_s, run.r.end_s
    issues = []
    for raw in synthesis["issues"]:
        if not raw["title"].strip():
            continue
        occurrences = []
        for o in raw["occurrences"]:
            s = to_seconds(o["start"])
            if s is None or not lo - 2 <= s <= hi + 2:
                continue
            s = min(max(s, lo), hi)
            e = to_seconds(o["end"])
            occurrences.append(Occurrence(start_s=s, end_s=min(e, hi) if e is not None and e > s else None,
                                          note=o["note"]))
        occurrences.sort(key=lambda o: o.start_s)
        first = occurrences[0] if occurrences else None
        issues.append(Issue(
            title=raw["title"].strip(), severity=raw["severity"], category=raw["category"],
            confidence=raw["confidence"], screen=raw["screen"],
            start_s=first.start_s if first else None, end_s=first.end_s if first else None,
            occurrences=occurrences, description=raw["description"], expected=raw["expected"],
            actual=raw["actual"], repro_steps=[s for s in raw["repro_steps"] if s.strip()],
            suggested_fix=raw["suggested_fix"],
            evidence=Evidence(on_screen_text=_unique(raw["on_screen_text"]),
                              narration=[] if run.silent else _unique(raw["narration"]))))
    return issues


# ---- pass 3: re-watch each issue --------------------------------------------------------------

def _check_window(run: _Run, issue: Issue) -> tuple[float, float]:
    first = issue.occurrences[0]
    lo, hi = run.r.start_s, run.r.end_s
    s, e = first.start_s - 6, (first.end_s or first.start_s) + 8
    if e - s < 12:
        e = s + 12
    e = min(e, s + 60, hi)
    s = max(lo, min(s, e - 12))
    return float(math.floor(s)), float(math.ceil(e))


def _verify(run: _Run, issues: list[Issue]) -> tuple[list[Issue], list[Issue]]:
    if not run.r.verify or not issues:
        return issues, []
    schema = gemini_schema(Verdict)
    total = len(issues)
    run.progress("verify", 0.80, f"Re-watching {total} issues to confirm them")

    def one(issue: Issue):
        run.check()
        if not issue.occurrences:
            return None
        s, e = _check_window(run, issue)
        brief = {"title": issue.title, "severity": issue.severity, "category": issue.category,
                 "screen": issue.screen, "description": issue.description, "expected": issue.expected,
                 "actual": issue.actual, "on_screen_text": issue.evidence.on_screen_text,
                 "first_seen": fmt(issue.occurrences[0].start_s),
                 "also_seen": [fmt(o.start_s) for o in issue.occurrences[1:8]]}
        prompt = prompts.check_prompt(run.r, brief, s, e)
        key = ["check", prompts.VERSION, run.r.verify_model, run.r.verify_fps, s, e, prompt]
        name = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:12]

        def call() -> dict:
            raw, _ = run.llm.generate(
                run.r.verify_model, [run.llm.video_part(run.file_ref, s, e, run.r.verify_fps), prompt],
                schema=schema, label=f"check {issue.title[:48]}", stage="verify", max_output_tokens=8192,
                media_resolution=run.r.media_resolution, cancel=run.cancel)
            return lenient(Verdict, raw).model_dump()

        return run.cached(run.out / "checks" / f"{name}.json", key, call), s, e

    kept, dismissed = [], []
    done = 0
    with ThreadPoolExecutor(max_workers=CHECK_WORKERS) as pool:
        futures = {pool.submit(one, issue): issue for issue in issues}
        for fut in as_completed(futures):
            issue = futures[fut]
            try:
                outcome = fut.result()
            except LLMError as exc:
                issue.verification = Verification(status="failed", reason=str(exc)[:300])
                outcome = None
            if outcome is not None and not _apply_verdict(issue, *outcome):
                dismissed.append(issue)
            else:
                kept.append(issue)
            done += 1
            run.progress("verify", 0.80 + 0.15 * done / total, f"Checked {done} of {total} issues")
    return kept, dismissed


def _apply_verdict(issue: Issue, verdict: dict, s: float, e: float) -> bool:
    """Fold a re-watch into the issue. False means the re-watch refuted it."""
    status = verdict["status"]
    issue.verification = Verification(status=status, reason=verdict["reason"])
    if status == "refuted":
        return False
    lo, hi = s - 2, e + 2
    start, end, shot = (to_seconds(verdict[k]) for k in ("start", "end", "evidence_t"))
    first = issue.occurrences[0]
    if start is not None and lo <= start <= hi:
        first.start_s = start
        if end is not None and start < end <= hi:
            first.end_s = end
        elif first.end_s is not None and first.end_s <= start:
            first.end_s = None
    if shot is not None and lo <= shot <= hi:
        issue.evidence.frame_t = shot
    issue.occurrences.sort(key=lambda o: o.start_s)
    issue.start_s, issue.end_s = issue.occurrences[0].start_s, issue.occurrences[0].end_s
    issue.evidence.on_screen_text = _unique(issue.evidence.on_screen_text + verdict["on_screen_text"])
    if status == "confirmed":
        issue.confidence = "high"
        issue.severity = verdict["severity"]
        if verdict["description"].strip():
            issue.description = verdict["description"].strip()
    else:
        issue.confidence = "low"
    return True


def _number(issues: list[Issue], prefix: str) -> None:
    issues.sort(key=lambda i: (SEV_RANK[i.severity], i.start_s if i.start_s is not None else 1e12))
    for n, issue in enumerate(issues, 1):
        issue.id = f"{prefix}-{n:02d}"


# ---- screenshots, timeline, usage -------------------------------------------------------------

def _screenshots(run: _Run, issues: list[Issue]) -> None:
    folder = run.out / "evidence"
    for old in folder.glob("*.jpg"):
        old.unlink()
    if not issues:
        return
    run.progress("screenshots", 0.96, "Saving a screenshot of each issue")
    last = max(0.0, run.info["duration_s"] - 0.3)

    def one(issue: Issue) -> None:
        t = issue.evidence.frame_t
        if t is None and issue.start_s is not None:
            lasts = (issue.end_s - issue.start_s) if issue.end_s else 2.0
            t = issue.start_s + min(1.0, lasts / 2)
        if t is None:
            return
        t = min(max(t, 0.0), last)
        if grab_frame(run.video, t, folder / f"{issue.id}.jpg"):
            issue.evidence.frame = f"evidence/{issue.id}.jpg"
            issue.evidence.frame_t = round(t, 2)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, issues))


def _region(found: dict) -> Region | None:
    box = found.get("box_2d") or []
    if not found.get("visible") or len(box) != 4:
        return None
    ymin, xmin, ymax, xmax = (min(max(int(v), 0), 1000) for v in box)
    if ymax <= ymin or xmax <= xmin:
        return None
    w, h = (xmax - xmin) / 1000, (ymax - ymin) / 1000
    if w * h > 0.8:          # a box around the whole screen says nothing about where to look
        return None
    return Region(x=xmin / 1000, y=ymin / 1000, w=round(w, 4), h=round(h, 4))


def _locate(run: _Run, issues: list[Issue]) -> None:
    """Find each issue's on-screen area in its screenshot, for the UI to outline over the video."""
    todo = [i for i in issues if i.evidence.frame]
    if not todo or not hasattr(run.llm, "image_part"):
        return
    model = locate_model()
    schema = gemini_schema(Located)
    run.progress("locate", 0.97, "Marking where each issue is on screen")

    def one(issue: Issue) -> None:
        run.check()
        frame = run.out / issue.evidence.frame
        prompt = prompts.locate_prompt(run.r, issue.title, issue.description, issue.evidence.on_screen_text)
        key = ["locate", prompts.VERSION, model, hashlib.sha256(frame.read_bytes()).hexdigest()[:16], prompt]

        def call() -> dict:
            raw, _ = run.llm.generate(model, [run.llm.image_part(frame), prompt], schema=schema,
                                      label=f"locate {issue.id}", stage="locate", max_output_tokens=4096,
                                      thinking_level="low", cancel=run.cancel)
            return lenient(Located, raw).model_dump()

        issue.region = _region(run.cached(run.out / "locate" / f"{issue.id}.json", key, call))

    failed = 0
    with ThreadPoolExecutor(max_workers=CHECK_WORKERS) as pool:
        for fut in as_completed([pool.submit(one, i) for i in todo]):
            try:
                fut.result()
            except LLMError:
                failed += 1
    if failed:
        run.warnings.append(f"Could not mark the on-screen area of {failed} issue(s).")


def _without_audio(video: Path, out: Path) -> Path:
    """A copy with the audio track dropped, so a run told to ignore narration cannot hear it."""
    target = out / f"{video.stem}.noaudio{video.suffix}"
    if target.exists():
        return target
    partial = out / f"{video.stem}.noaudio.partial{video.suffix}"
    done = subprocess.run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video),
                           "-map", "0:v:0", "-c", "copy", "-an", str(partial)], capture_output=True, timeout=3600)
    if done.returncode != 0:
        partial.unlink(missing_ok=True)
        raise RuntimeError("could not drop the audio track: " + done.stderr.decode(errors="replace")[:200])
    partial.replace(target)
    return target


LINK_PAD_S = 0.5   # a segment counts as during an issue if it overlaps its span, give or take this


def _norm(text: str) -> str:
    return " ".join("".join(c.lower() if c.isalnum() else " " for c in text).split())


MAX_LINK_SPAN_S = 8.0   # an issue that lasts the whole recording is only tied to what was said near its screenshot


def _span(start: float | None, end: float | None, frame_t: float | None) -> tuple[float | None, float | None]:
    if start is not None and end is not None and end - start > MAX_LINK_SPAN_S:
        if frame_t is not None:
            return frame_t - 2.0, frame_t + 2.0
        return start, start + MAX_LINK_SPAN_S
    return start, end


def _link_speech(issues: list[Issue], speech: list[SpeechSegment]) -> None:
    """Number the segments, then list on each issue the ones said during it, at its screenshot, or quoted by it."""
    for n, seg in enumerate(speech, 1):
        seg.id = f"SEG-{n:02d}"
    for issue in issues:
        spans = [_span(s, e, issue.evidence.frame_t)
                 for s, e in ([(o.start_s, o.end_s) for o in issue.occurrences] or [(issue.start_s, issue.end_s)])]
        quotes = [q for q in (_norm(x) for x in issue.evidence.narration) if len(q) >= 8]
        refs = []
        for seg in speech:
            seg_end = seg.end_s if seg.end_s is not None else seg.start_s + 2.0
            during = any(s is not None and seg.start_s <= (e if e is not None else s + 2.0) + LINK_PAD_S
                         and seg_end >= s - LINK_PAD_S for s, e in spans)
            at_frame = (issue.evidence.frame_t is not None
                        and seg.start_s - LINK_PAD_S <= issue.evidence.frame_t <= seg_end + LINK_PAD_S)
            text = _norm(seg.text)
            cited = any(q in text or text in q for q in quotes)
            if during or at_frame or cited:
                refs.append(seg.id)
        issue.speech_refs = refs


def _timeline(run: _Run, logs: list[dict | None]) -> tuple[list[TimelineEvent], list[SpeechSegment]]:
    """Events and narration from every clip, each moment taken from one clip only."""
    events, speech = [], []
    for i, ((s, e), log) in enumerate(zip(run.clips, logs)):
        if log is None:
            continue
        lo = s + OVERLAP_S if i else s
        for ev in log["events"]:
            t = to_seconds(ev["t"])
            if t is None or not lo - 0.5 <= t <= e + 1:
                continue
            end = to_seconds(ev["t_end"])
            events.append(TimelineEvent(t_s=t, end_s=end if end is not None and end > t else None,
                                        kind=ev["kind"], screen=ev["screen"], text=ev["text"]))
        if run.silent:
            continue
        for sp in log["speech"]:
            t = to_seconds(sp["t"])
            if t is None or not lo - 0.5 <= t <= e + 1 or not sp["text"].strip():
                continue
            end = to_seconds(sp["t_end"])
            speech.append(SpeechSegment(start_s=t, end_s=end if end is not None and end > t else None,
                                        text=sp["text"].strip()))
    events.sort(key=lambda x: x.t_s)
    speech.sort(key=lambda x: x.start_s)
    return events, speech


def _usage(run: _Run, started: float) -> Usage:
    stages: dict[str, StageUsage] = {}
    unpriced = set()
    for c in run.llm.calls:
        st = stages.setdefault(c["stage"], StageUsage())
        st.calls += 1
        st.tokens_in += c["tokens_in"]
        st.tokens_out += c["tokens_out"]
        st.seconds += c["seconds"]
        if c["cost_usd"] is None:
            unpriced.add(c["model"])
        else:
            st.cost_usd += c["cost_usd"]
    for st in stages.values():
        st.cost_usd, st.seconds = round(st.cost_usd, 4), round(st.seconds, 1)
    if unpriced:
        run.warnings.append(f"No price on file for {', '.join(sorted(unpriced))}; the cost leaves it out.")
    return Usage(
        model=run.r.model, verify_model=run.r.verify_model if run.r.verify else None,
        calls=sum(s.calls for s in stages.values()),
        tokens_in=sum(s.tokens_in for s in stages.values()),
        tokens_out=sum(s.tokens_out for s in stages.values()),
        cost_usd=round(sum(s.cost_usd for s in stages.values()), 4),
        seconds=round(time.time() - started, 1),
        upload_reused=bool(run.file_ref.get("reused")), cached_steps=run.cached_steps, by_stage=stages)


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
