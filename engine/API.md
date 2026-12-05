# Video analysis API

`python va.py serve` starts it on `http://127.0.0.1:8765` (`--host`, `--port` to change).
JSON in and out. All times are seconds from the start of the recording. Types for every
shape below are in `contract/pipeline.ts`; `GET /api/schema` gives the JSON Schemas.

## The usual flow

```
POST /api/uploads            body: the video file      → 201 { upload_id, probe, suggested }
POST /api/jobs               { source, settings }      → 202 job
GET  /api/jobs/{id}          poll every 1–2 s          → job (status, progress, message)
GET  /api/jobs/{id}/result   when status is "done"     → result
```

`contract/pipeline.ts` does exactly this. It is a drop-in for the UI's `lib/analysis/pipeline.ts`.

## Endpoints

| Method | Path | Does |
|---|---|---|
| GET | `/api/health` | `{ ok, version, gemini_key, data_dir }`. `gemini_key` false means jobs will fail. |
| GET | `/api/options` | Depths (with model and whether issues are re-watched), devices, focus areas, models with prices, default settings, limits. Build the settings panel from this. |
| GET | `/api/schema` | JSON Schema of the result and of settings. |
| POST | `/api/uploads` | Body is the raw video. Headers: `Content-Type` (the video's type), `X-Filename` (URL-encoded name). Up to 2 GB. Returns `201 { upload_id, filename, path, size_bytes, created_at, probe, suggested }`. |
| POST | `/api/probe` | `{ source }` → `{ source, probe, suggested }` without starting anything. |
| POST | `/api/estimate` | `{ source, settings }` → `{ model, verify_model, fps, clips, tokens_in, cost_usd, minutes, note }`. |
| POST | `/api/jobs` | `{ source, settings }` → `202` job. Bad settings fail here (`422`), as does a range outside the video (`400`). |
| GET | `/api/jobs` | `{ jobs: [...] }`, newest first. Jobs survive restarts. |
| GET | `/api/jobs/{id}` | The job. Poll this. |
| GET | `/api/jobs/{id}/result` | The result. `409` until the job is done. |
| GET | `/api/jobs/{id}/report.md` | The same result as a Markdown report. |
| GET | `/api/jobs/{id}/video` | The source video, with `Range` support, for a `<video>` tag. |
| GET | `/api/jobs/{id}/evidence/{ISS-01}.jpg` | The screenshot for an issue. `issue.evidence.frame` holds the relative path. |
| POST | `/api/jobs/{id}/cancel` | Stops after the current step. `409` if the job is not running. |
| POST | `/api/jobs/{id}/retry` | Re-runs a failed, canceled or interrupted job. Finished steps are reused, not paid for again. |

Any video ffmpeg can read is accepted. A recording written as a stream, like a browser's
MediaRecorder WebM, states no duration: `probe.duration_from` is then `"packets"` (measured from the
video packets, not the header), and the job copies it into an indexed file before sending it to Gemini.

### source

One of:

- `{ "upload_id": "20261204-161350-3f4f28" }` for a file sent to `/api/uploads`
- `{ "path": "C:/Users/me/Videos/run.mp4" }` for a file on this machine, inside `VA_ALLOWED_ROOTS`
- `{ "job_id": "..." }` for the same video as an earlier job, e.g. to run it again at another depth

### settings

Every field is optional.

| Field | Values | Default |
|---|---|---|
| `depth` | `fast`, `balanced`, `thorough` | `balanced` |
| `device` | `auto`, `mobile`, `tablet`, `desktop` | `auto`, guessed from the frame shape |
| `focus` | any of `visual`, `layout`, `state`, `error`, `ux`, `perf`, `a11y`, `copy` | all. Focus steers attention; serious problems outside it are still reported. |
| `context` | up to 4000 characters | What the app is, what you were testing, what "working" looks like. The single best lever on quality. |
| `start`, `end` | seconds, or `MM:SS` / `H:MM:SS` | the whole video |
| `model` | a Gemini model id | the depth's model |
| `fps` | above 0, up to 10 | the depth's rate: higher for recordings up to 5 minutes |
| `verify` | `true` / `false` | on for `balanced` and `thorough`: each issue is re-watched and refuted ones move to `dismissed` |
| `narration` | `true` / `false` | on: when the video has audio, the narrator's words are transcribed and used. Off: the audio track is dropped before upload and the picture alone is analyzed |

### job

```json
{
  "id": "20261204-161350-3f4f28",
  "status": "running",
  "stage": "watch",
  "progress": 0.42,
  "message": "Watching clip 3 of 6",
  "created_at": "2026-12-04T16:13:50+00:00", "started_at": "...", "finished_at": null,
  "source": { "kind": "upload", "path": "...", "name": "run.mp4", "upload_id": "..." },
  "settings": { "depth": "balanced", "context": "..." },
  "error": null,
  "summary": null
}
```

`status`: `queued`, `running`, `done`, `failed`, `canceled`, `interrupted` (the server stopped
mid-run; retry resumes it). `stage`: `probe`, `upload`, `watch`, `merge`, `verify`,
`screenshots`, `locate`, `report`, `done`. `progress` runs 0 to 1. Show `message` as the status
line. When done, `summary` holds `{ issues, dismissed, counts, device, duration_s, model,
cost_usd, seconds, warnings }`.

### result

```
summary, counts {critical, major, minor, info}
issues[]       id ISS-01…, title, severity, category, confidence, screen,
               start_s, end_s, occurrences[{start_s, end_s, note}],
               description, expected, actual, repro_steps[], suggested_fix,
               evidence {on_screen_text[], narration[], frame, frame_t},
               speech_refs[],   // ids of the speech segments said during or about the issue
               region {x, y, w, h} | null,
               verification {status, reason}
dismissed[]    same shape, id DIS-01…: refuted on re-watch, kept so you can disagree
flows[]        name, start_s, end_s, outcome (completed | failed | abandoned | unclear), note
timeline[]     t_s, end_s, kind (action | navigation | state | loading | message | other), screen, text
speech[]       start_s, end_s, text (empty when the recording is silent)
open_questions[], warnings[]
video, device, settings, usage {model, calls, tokens_in, tokens_out, cost_usd, seconds, cached_steps, by_stage}
```

- `severity`: `critical` (crash, data loss, task blocked), `major` (a main feature fails or
  shows wrong results), `minor` (works, but needs a workaround or hurts the experience), `info`
  (cosmetic or a note).
- `speech[]` in the result is the transcript: `{id: "SEG-01", start_s, end_s, text}` in time order, with start and end snapped to the audio. `video.audio` is `{present, silent, peak_db, used}`; `used` is false when narration was off or the track silent.
- `region` is where to look in the frame, as fractions of its width and height, measured on the
  issue's screenshot at `evidence.frame_t`. Null when the problem is not visible in one frame
  (a delay, say).
- `verification.status`: `confirmed`, `uncertain` (kept, confidence lowered), `skipped`
  (re-watch off), `failed` (the re-watch call failed; the issue is kept).
- Warnings say what limited the run: no audio track, silent audio, a clip that could not be
  analyzed, issues whose area could not be marked.

## Errors

Every error is `{ "error": "..." }`, plus `details` (the validation errors) on `422`.

| Status | When |
|---|---|
| 400 | Malformed request, or a range outside the video |
| 403 | Origin not in `VA_CORS_ORIGINS`, or a path outside `VA_ALLOWED_ROOTS` |
| 404 | No such job, upload, file or route |
| 409 | Result not ready; cancel of a job that is not running; retry of a running or finished job |
| 410 | The job's source video was deleted |
| 411, 413 | Upload without a length, or over 2 GB |
| 415 | Not JSON, or an upload ffmpeg cannot read as video |
| 422 | Invalid settings |

## Browsers and security

The server listens on 127.0.0.1 only and has no login, so it trusts only these callers:

- Browser pages from `VA_CORS_ORIGINS` (comma-separated; default `localhost:3417`, `:3000` and `:5173`
  on `localhost` and `127.0.0.1`, and the Recording Analyzer desktop app once built:
  `http://tauri.localhost` and `https://tauri.localhost` on Windows, `tauri://localhost` on macOS
  and Linux). One `*` may stand for one DNS label: `https://*.example.app`. Chromium browsers let
  https pages (a hosted preview, say) call it:
  they treat `127.0.0.1` as secure, and the server answers Private Network Access preflights.
- Programs that send no `Origin` (curl, scripts).

Other browser pages get `403`. Local `path` sources must be inside `VA_ALLOWED_ROOTS`
(separated by `;` on Windows; default: your home folder, and `recording-analyzer` in the system
temp folder, where the desktop app and `recan-mcp` save device recordings).
