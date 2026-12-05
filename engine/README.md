# Video analysis

Finds UI and UX bugs in screen recordings of app testing on phones, tablets and desktops.
Gemini watches the recording itself, picture and narration together, in clips; nothing is
judged from a handful of sampled frames. Every issue comes with times, a screenshot, the
on-screen area to look at, steps to reproduce, expected and actual behavior, and a fix hint.

## How a run works

1. **Probe**: duration, frame size and audio level. The frame shape gives a device guess, and a
   silent audio track is noted, so the model is told not to listen for narration.
2. **Plan**: the range is cut into equal clips of about 120k tokens each, overlapping by 5 s.
3. **Upload** once to the Gemini Files API. The same file is reused for 48 hours (matched by
   content hash), whatever the settings.
4. **Watch**: the model watches each clip, in parallel, and logs every action, every problem it
   sees or hears, and the narration.
5. **Merge**: one call turns the clip logs into distinct issues, each with every time it occurred.
6. **Re-watch** (balanced and thorough): each issue's 12–60 s window is shown again to check it.
   Refuted issues move to `dismissed`; confirmed ones get exact times and on-screen text.
7. **Screenshots**: one frame per issue, at the moment that shows it best.
8. **Locate**: a quick model marks the issue's area in its screenshot, for the UI to outline.
9. **Report**: `result.json` (the API's result) and `report.md`.

Every model reply is stored in the job folder. Running the same video and settings again,
or retrying a stopped job, reuses them: you pay only for steps that changed.

## Quick start

```powershell
python va.py probe "C:\path\recording.mp4"
```
```powershell
python va.py run "C:\path\recording.mp4" --context "What the app is, what you tested, what should happen"
```
```powershell
python va.py serve
```

`probe` prints what the video is and what each depth would cost. `run` analyzes it and prints
where the report is; Ctrl+C stops after the current step. `serve` starts the HTTP API for the
UI on `http://127.0.0.1:8765` (see [API.md](API.md)). `python va.py models` lists depths,
models and prices.

`run` options: `--depth fast|balanced|thorough`, `--device auto|mobile|tablet|desktop`,
`--context TEXT`, `--context-file FILE`, `--focus visual,layout,...`, `--start MM:SS`,
`--end MM:SS`, `--model ID`, `--fps N`, `--verify/--no-verify`.

## Depths

| Depth | Finds issues with | Re-watch | Frames per second (≤ 5 min / longer) | 36-min desktop recording |
|---|---|---|---|---|
| fast | Gemini 4 Hydrogen | no | 2 / 1 | about $2, 7 min |
| **balanced** (default) | Gemini 4 Neon | Gemini 4 Hydrogen | 2 / 1 | about $9, 15 min |
| thorough | Gemini 4 Neon | Gemini 4 Neon, 3 fps | 3 / 2 | about $18, 18 min |

Cost grows with length and with how much goes wrong on screen: each issue found is merged,
re-watched and located. A 3-minute recording costs a tenth of these.

These were chosen by showing five models the same 6 minutes of a real 36-minute desktop
recording (silent, 1 fps, same prompt):

| Model | Problems logged | Cost | Time |
|---|---|---|---|
| Gemini 4 Neon | 23 | $0.63 | 184 s |
| Gemini 4 Hydrogen | 16 | $0.25 | 71 s |
| Gemini 4 Carbon | 14 | $0.71 | 172 s |
| Gemini 3.8 Flash | 4 | $0.10 | 51 s |
| Gemini 3.1 Pro | 3 | $0.31 | 71 s |

Neon's and Hydrogen's lists were specific and checkable (exact on-screen text, counts that
disagree between panels, clipped controls), and covered most of what an earlier full audit had
found in that window, plus problems it had missed.

The whole recording at **balanced** then gave 93 issues (2 critical, 35 major, 43 minor,
13 info) in 13.8 minutes for $9.32. The re-watch confirmed 91 and dismissed 2 (one because the
tester had pressed Cancel, not Apply). That covered 17 of the 20 issues an earlier whole-video
Gemini 3.1 Pro audit listed, plus about 75 it had not. `contract/sample-result.json` is a
trimmed copy of that result, with names and emails replaced.

Run the comparison again when models change:

```powershell
python tools/compare_models.py "C:\path\recording.mp4" --start 06:00 --end 12:00 --models gemini-4-neon,gemini-4-hydrogen --context "..."
```

## Context matters most

The `context` setting (up to 4000 characters) goes to every step. Say what the app is, what you
were testing, and what "working" looks like: "Save should show a toast and return to the list"
lets the model call a missing toast a bug instead of guessing. Known issues and things to
ignore belong there too.

Narrate while recording when you can. The model hears it, quotes it as evidence, and treats
"that's wrong" or "why is this slow" as a lead. Check the microphone first: a silent track
produces a warning and a picture-only analysis.

## Estimates

`probe`, `/api/estimate` and the UI show a cost and time before anything runs. They come from
token counts per frame and per second of audio, and from per-model output sizes, speeds and
issue counts measured on real runs (`MODEL_PROFILE` in `plan.py`; a busy 36-minute recording
gave 95 issues with Neon). Busy recordings produce more issues and cost more. A run's real
tokens, cost and time are in `result.json` under `usage` and, per call, in `calls.jsonl`.

## Files

```
DATA_DIR/                       %USERPROFILE%\.openclaw\workspace\data\video_analysis, or VA_DATA_DIR
  gemini_files.json             uploads the Files API still holds
  uploads/<id>/                 videos sent to POST /api/uploads
  jobs/<id>/
    job.json                    status and progress
    plan.json                   resolved settings, clips, audio level, probe
    clips/clip_01.json …        what the model logged in each clip
    merge.json                  the issues before re-watch
    checks/*.json               re-watch verdicts
    locate/*.json               on-screen boxes
    evidence/ISS-01.jpg …       screenshots
    result.json                 the result (shape in API.md)
    report.md                   the result as a readable report
    calls.jsonl                 every model call: tokens, cost, seconds, errors
    error.txt                   the traceback, when a job fails
```

## Environment

| Variable | Default | Does |
|---|---|---|
| `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | read from `.env.local` in `~/.openclaw/workspace`, `~`, or `~/Desktop/Programming/clawd-ops` | The Gemini API key. Never commit it. |
| `VA_DATA_DIR` | `~/.openclaw/workspace/data/video_analysis` | Where jobs and uploads live |
| `VA_FFMPEG`, `VA_FFPROBE` | found on PATH | ffmpeg and ffprobe |
| `VA_KEEP_UPLOADS` | `1` | `0` deletes the video from the Files API after each run (the next run uploads it again) |
| `VA_CORS_ORIGINS` | localhost:3417, :3000 and :5173, and the desktop app (`tauri.localhost`, `tauri://localhost`) | Browser pages allowed to call the API |
| `VA_ALLOWED_ROOTS` | your home folder, and the desktop app's recordings folder | Folders the API may read videos from by path (`;`-separated) |
| `VA_LOCATE_MODEL` | `gemini-3.8-flash` | The model that marks on-screen areas |

## The UI

`contract/pipeline.ts` replaces the UI's `lib/analysis/pipeline.ts`; the signature of
`analyzeVideo` does not change. Start `python va.py serve` first. If the API runs elsewhere,
set `NEXT_PUBLIC_VIDEO_ENGINE_URL`. It maps the UI's choices like this:

- Depth, device and focus pass through. The UI's "Interaction / state" covers the engine's
  `state` and `error`.
- Sampling `1`, `2` or `5` sets the frame rate; `auto` and `scene` leave it to the depth.
- Project context and the video's notes become `context`.
- "Repro steps" and "Suggest fixes" off hide those fields; the engine always produces them.
- Issues come back in time order, with `region` as fractions of the frame, as the player expects.

The UI is now the Recording Analyzer, which also runs as a desktop app (Tauri 2, `pnpm desktop`)
with Android, iOS Simulator and Browser panes whose recordings join the queue. The same drop-in
serves it; the engine already allows the app's origins and reads its recordings:

- Under `pnpm desktop` the window shows the dev server, so calls come from `localhost:3417`. The
  built app calls from `http://tauri.localhost` (Windows) or `tauri://localhost` (macOS, Linux).
  Both are allowed by default. The app's CSP is off; if one is added, it needs
  `connect-src http://127.0.0.1:8765`.
- Android and iOS Simulator recordings are ordinary MP4s. Android's `screenrecord` stops at 3
  minutes by itself.
- Browser-pane recordings come from the browser's MediaRecorder. A WebM from it has no duration
  or index; the engine measures it from the packets and copies it into an indexed file before
  upload. Checked with 20 seconds of a real screen recording written the same way (VP9 WebM, no
  duration): 12 issues, $0.14.
- None of the three panes records sound (adb and simctl cannot, and the Browser pane asks for
  `audio: false`), so the model never hears narration from them. Recording the microphone in the
  Browser pane would help most.
- `recan-mcp`'s `stop_recording` returns a path in the system temp folder's `recording-analyzer`
  folder, which `POST /api/jobs` with `{ "source": { "path": ... } }` accepts as it is.

The same file types the engine's full result (`EngineResult`) and exports `fetchEngineResult`,
`engineUrl` and `cancelJob`. Things the engine returns that the UI does not show yet:

- a cost and time estimate per depth as soon as a file is uploaded (`suggested.estimates`)
- a screenshot per issue (`evidence.frame`), and every time it happened (`occurrences`)
- whether the re-watch confirmed it (`verification`), and the issues it dismissed
- what the developer said (`speech`, `evidence.narration`) and the on-screen text quoted
- the user flows tried and whether each worked (`flows`), and a timeline of every action

## Privacy

Recordings are uploaded to Google's Gemini Files API and kept there for 48 hours unless
`VA_KEEP_UPLOADS=0`. Screen recordings often show email addresses, keys and webcam images:
trim or blur those before analysis when it matters. Screenshots and reports stay on this
machine.

## Requirements and tests

Python 3.12 with `google-genai` (1.73) and `pydantic` 2, and ffmpeg with ffprobe. To install the
packages, run `pip install -r requirements.txt`, ideally in a virtual environment. The repo's
[README](../README.md) shows how to set one up on a Mac or Windows.

To run the tests, from this folder:

```powershell
python -X utf8 -m unittest discover -s tests -t .
```

The tests need no network or key: a scripted stand-in plays Gemini, and ffmpeg makes the videos.
