/**
 * Drop-in for the UI's lib/analysis/pipeline.ts: runs the real video analysis engine.
 *
 * Start the engine first:   python va.py serve      (http://127.0.0.1:8765)
 * Point the UI elsewhere:   NEXT_PUBLIC_VIDEO_ENGINE_URL=http://host:port
 *
 * analyzeVideo keeps the UI's signature. It uploads the file once per File object, starts a job,
 * reports the job's progress, and maps the engine's result onto the UI's types. Aborting cancels
 * the job on the server; finished steps are stored there, so running the same file again resumes.
 *
 * The engine's full result (screenshots, re-watch verdicts, timeline, narration, cost) is typed
 * below as EngineResult; fetchEngineResult(jobId) returns it and engineUrl() builds links to its
 * report, screenshots and video.
 */
import type { AnalysisResult, AnalyzeInput, FocusArea, Issue, ProgressUpdate } from './types'

export const ENGINE_URL = (process.env.NEXT_PUBLIC_VIDEO_ENGINE_URL ?? 'http://127.0.0.1:8765').replace(/\/+$/, '')

const UPLOAD_SHARE = 5 // percent of the progress bar spent copying the file to the engine
const POLL_MS = 1500
const MAX_CONTEXT = 4000 // the engine refuses longer notes

export async function analyzeVideo(
  input: AnalyzeInput,
  onProgress: (update: ProgressUpdate) => void,
  signal: AbortSignal,
): Promise<AnalysisResult> {
  const started = performance.now()
  const uploadId = await uploadOnce(input.file, onProgress, signal)
  onProgress({ progress: UPLOAD_SHARE, stage: 'Starting' })
  // Not abortable mid-request: the job may start on the server either way, and it needs its id to be canceled.
  const job = await api<EngineJob>('POST', '/api/jobs', { source: { upload_id: uploadId }, settings: engineSettings(input) })
  if (signal.aborted) {
    cancelJob(job.id)
    throw aborted()
  }
  await follow(job.id, onProgress, signal)
  const result = await fetchEngineResult(job.id, signal)
  return toAnalysisResult(result, input, performance.now() - started)
}

export function fetchEngineResult(jobId: string, signal?: AbortSignal): Promise<EngineResult> {
  return api<EngineResult>('GET', `/api/jobs/${jobId}/result`, undefined, signal)
}

/** Links into a finished job: engineUrl(id, 'report.md'), engineUrl(id, issue.evidence.frame), engineUrl(id, 'video'). */
export function engineUrl(jobId: string, path: string): string {
  return `${ENGINE_URL}/api/jobs/${jobId}/${path.replace(/^\/+/, '')}`
}

// ---- UI settings → engine settings ---------------------------------------------------------------

// The UI's "Interaction / state" covers what the engine splits into state and error.
const FOCUS_TO_ENGINE: Record<FocusArea, EngineCategory[]> = {
  visual: ['visual'],
  layout: ['layout'],
  state: ['state', 'error'],
  ux: ['ux'],
  a11y: ['a11y'],
  perf: ['perf'],
  copy: ['copy'],
}

const CATEGORY_TO_UI: Record<EngineCategory, FocusArea> = {
  visual: 'visual',
  layout: 'layout',
  state: 'state',
  error: 'state',
  ux: 'ux',
  perf: 'perf',
  a11y: 'a11y',
  copy: 'copy',
}

function engineSettings({ device, notes, settings }: AnalyzeInput): EngineSettings {
  const context = [settings.projectContext.trim(), notes.trim() && `About this recording: ${notes.trim()}`]
    .filter(Boolean)
    .join('\n\n')
  return {
    depth: settings.depth,
    device,
    // Focus steers attention; the engine still reports anything serious outside it.
    focus: settings.focus.flatMap((f) => FOCUS_TO_ENGINE[f] ?? []),
    context: context.slice(0, MAX_CONTEXT),
    // 'auto' and 'scene' let the depth pick the frame rate.
    fps: settings.sampling === 'auto' || settings.sampling === 'scene' ? undefined : Number(settings.sampling),
    narration: settings.useNarration,
  }
}

// ---- engine result → UI result -------------------------------------------------------------------

function toAnalysisResult(r: EngineResult, { settings }: AnalyzeInput, elapsedMs: number): AnalysisResult {
  const issues: Issue[] = r.issues
    .map((i) => {
      const start = i.start_s ?? i.occurrences[0]?.start_s ?? r.video.range_s[0]
      return {
        id: i.id,
        start,
        end: i.end_s != null && i.end_s > start + 0.5 ? i.end_s : undefined,
        severity: i.severity,
        category: CATEGORY_TO_UI[i.category] ?? 'state',
        title: i.title,
        description: describe(i),
        reproSteps: settings.reproSteps && i.repro_steps.length ? i.repro_steps : undefined,
        suggestedFix: settings.suggestFixes && i.suggested_fix ? i.suggested_fix : undefined,
        region: i.region ?? undefined,
        regionAt: i.region ? (i.evidence.frame_t ?? undefined) : undefined,
        frameAt: i.evidence.frame_t ?? undefined,
        speechRefs: i.speech_refs ?? [],
      }
    })
    .sort((a, b) => a.start - b.start)

  const notes = [
    r.dismissed.length ? `${r.dismissed.length} more dismissed on re-watch.` : '',
    ...r.warnings,
  ].filter(Boolean)
  return {
    summary: [r.summary, ...notes].filter(Boolean).join(' '),
    issues,
    transcript: r.speech.map((s, n) => ({
      id: s.id || `SEG-${String(n + 1).padStart(2, '0')}`,
      start: s.start_s,
      end: s.end_s ?? undefined,
      text: s.text,
    })),
    audio: { present: r.video.audio.present, used: r.video.audio.used ?? r.video.audio.present },
    framesAnalyzed: Math.round((r.settings.end_s - r.settings.start_s) * r.settings.fps),
    elapsedMs: Math.round(elapsedMs),
  }
}

function describe(i: EngineIssue): string {
  return [
    i.description,
    i.expected && `Expected: ${i.expected}`,
    i.actual && `Actual: ${i.actual}`,
    i.verification.status === 'uncertain' && 'The re-watch could not confirm this.',
  ]
    .filter(Boolean)
    .join('\n')
}

// ---- transport -----------------------------------------------------------------------------------

const uploaded = new WeakMap<File, string>()

async function uploadOnce(file: File, onProgress: (u: ProgressUpdate) => void, signal: AbortSignal): Promise<string> {
  const known = uploaded.get(file)
  if (known) return known
  const id = await upload(file, onProgress, signal)
  uploaded.set(file, id)
  return id
}

// XMLHttpRequest rather than fetch: it reports upload progress.
function upload(file: File, onProgress: (u: ProgressUpdate) => void, signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(aborted())
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${ENGINE_URL}/api/uploads`)
    xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream')
    xhr.setRequestHeader('X-Filename', encodeURIComponent(file.name))
    xhr.responseType = 'json'
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        onProgress({ progress: Math.floor((e.loaded / e.total) * UPLOAD_SHARE), stage: 'Uploading' })
      }
    }
    xhr.onload = () =>
      xhr.status === 201 ? resolve((xhr.response as EngineUpload).upload_id) : reject(httpError(xhr.status, xhr.response))
    xhr.onerror = () => reject(unreachable())
    xhr.onabort = () => reject(aborted())
    signal.addEventListener('abort', () => xhr.abort(), { once: true })
    xhr.send(file)
  })
}

/** Stops a job after its current step. Not tied to any signal, and kept alive if the page is closing. */
export function cancelJob(jobId: string): void {
  void fetch(`${ENGINE_URL}/api/jobs/${jobId}/cancel`, { method: 'POST', keepalive: true }).catch(() => {})
}

async function follow(jobId: string, onProgress: (u: ProgressUpdate) => void, signal: AbortSignal): Promise<EngineJob> {
  const cancel = () => cancelJob(jobId)
  signal.addEventListener('abort', cancel, { once: true })
  try {
    let misses = 0
    for (;;) {
      await sleep(POLL_MS, signal)
      let job: EngineJob
      try {
        job = await api<EngineJob>('GET', `/api/jobs/${jobId}`, undefined, signal)
        misses = 0
      } catch (err) {
        if (signal.aborted || ++misses > 5) throw err
        continue
      }
      onProgress({
        progress: Math.min(99, UPLOAD_SHARE + Math.round(job.progress * (100 - UPLOAD_SHARE))),
        stage: job.message,
      })
      if (job.status === 'done') return job
      if (job.status !== 'queued' && job.status !== 'running') {
        throw new Error(job.error ?? `${job.message} (job ${job.id})`)
      }
    }
  } finally {
    signal.removeEventListener('abort', cancel)
  }
}

async function api<T>(method: 'GET' | 'POST', path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let res: Response
  try {
    res = await fetch(ENGINE_URL + path, {
      method,
      signal,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (err) {
    if (signal?.aborted) throw err
    throw unreachable()
  }
  const data = await res.json().catch(() => null)
  if (!res.ok) throw httpError(res.status, data)
  return data as T
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(aborted())
    const t = setTimeout(() => {
      signal.removeEventListener('abort', stop)
      resolve()
    }, ms)
    const stop = () => {
      clearTimeout(t)
      reject(aborted())
    }
    signal.addEventListener('abort', stop, { once: true })
  })
}

const aborted = () => new DOMException('Aborted', 'AbortError')
const unreachable = () =>
  new Error(`The analysis engine is not reachable at ${ENGINE_URL}. Start it with: python va.py serve`)

function httpError(status: number, data: unknown): Error {
  const d = data as { error?: string; details?: { loc?: unknown[]; msg?: string }[] } | null
  const detail = d?.details?.map((x) => `${(x.loc ?? []).join('.')}: ${x.msg}`).join('; ')
  return new Error(`Engine ${status}: ${d?.error ?? 'request failed'}${detail ? ` (${detail})` : ''}`)
}

// ---- engine types (GET /api/schema has the JSON Schema) ------------------------------------------

export type EngineSeverity = 'critical' | 'major' | 'minor' | 'info'
export type EngineCategory = 'visual' | 'layout' | 'state' | 'error' | 'ux' | 'perf' | 'a11y' | 'copy'
export type EngineDepth = 'fast' | 'balanced' | 'thorough'
export type EngineDevice = 'mobile' | 'tablet' | 'desktop'

/** POST /api/jobs { source, settings }. Every field is optional. */
export type EngineSettings = {
  depth?: EngineDepth
  device?: 'auto' | EngineDevice
  focus?: EngineCategory[] // empty: all
  context?: string // up to 4000 characters: what the app is and what was being tested
  start?: number | string // seconds or MM:SS
  end?: number | string
  model?: string // overrides the depth's model
  fps?: number // overrides the depth's frame rate, up to 10
  verify?: boolean // re-watch each issue to confirm it; on for balanced and thorough
  narration?: boolean // default true: use the narrator's words when there is audio; false analyzes the picture alone
}

export type EngineSource = { upload_id: string } | { path: string } | { job_id: string }

export type EngineJobStatus = 'queued' | 'running' | 'done' | 'failed' | 'canceled' | 'interrupted'

export type EngineJob = {
  id: string
  status: EngineJobStatus
  stage: string // probe, upload, watch, merge, verify, screenshots, locate, report, done
  progress: number // 0 to 1
  message: string // human-readable, e.g. "Watching clip 2 of 6"
  created_at: string
  started_at: string | null
  finished_at: string | null
  source: { kind: 'upload' | 'path' | 'job'; path: string; name: string; upload_id?: string; from_job?: string }
  settings: EngineSettings
  error: string | null
  summary: {
    issues: number
    dismissed: number
    counts: Record<EngineSeverity, number>
    device: EngineDevice
    duration_s: number
    model: string
    cost_usd: number
    seconds: number
    warnings: number
  } | null
}

export type EngineProbe = {
  name: string
  path: string
  size_bytes: number
  duration_s: number
  duration_from: 'header' | 'packets' // packets: the file states no length (a browser recording), so it was measured
  width: number
  height: number
  fps: number
  rotation: number
  video_codec: string
  container: string
  has_audio: boolean
  audio_codec: string | null
  mime_type: string | null
}

export type EngineEstimate = {
  model: string
  verify_model: string | null
  fps: number
  clips: number
  tokens_in: number
  cost_usd: number | null
  minutes: number
  note: string
}

/** POST /api/uploads (body: the file; header X-Filename) and POST /api/probe. */
export type EngineUpload = {
  upload_id: string
  filename: string
  path: string
  size_bytes: number
  created_at: string
  probe: EngineProbe
  suggested: {
    device: { type: EngineDevice; reason: string; confidence: 'high' | 'medium' | 'low' }
    estimates: Record<EngineDepth, EngineEstimate>
  }
}

export type EngineIssue = {
  id: string // ISS-01, or DIS-01 when dismissed
  title: string
  severity: EngineSeverity
  category: EngineCategory
  confidence: 'high' | 'medium' | 'low'
  screen: string
  start_s: number | null
  end_s: number | null
  occurrences: { start_s: number; end_s: number | null; note: string }[]
  description: string
  expected: string
  actual: string
  repro_steps: string[]
  evidence: {
    on_screen_text: string[]
    narration: string[]
    frame: string | null // e.g. evidence/ISS-01.jpg: engineUrl(jobId, frame)
    frame_t: number | null
  }
  region: { x: number; y: number; w: number; h: number } | null // fractions of the frame
  suggested_fix: string
  verification: { status: 'confirmed' | 'refuted' | 'uncertain' | 'skipped' | 'failed'; reason: string }
  speech_refs?: string[] // ids of the speech segments said during or about the issue; absent in older jobs
}

export type EngineStageUsage = { calls: number; tokens_in: number; tokens_out: number; cost_usd: number; seconds: number }

export type EngineResult = {
  schema_version: string
  job_id: string
  created_at: string
  video: {
    name: string
    path: string
    size_bytes: number
    duration_s: number
    width: number
    height: number
    fps: number
    orientation: 'portrait' | 'landscape' | 'square'
    audio: { present: boolean; silent: boolean; peak_db: number | null; used?: boolean } // used absent in older jobs
    range_s: [number, number]
  }
  device: { type: EngineDevice; source: 'auto' | 'user'; reason: string; observed: string }
  settings: {
    depth: string
    device: string
    focus: string[]
    context: string
    start_s: number
    end_s: number
    model: string
    fps: number
    verify: boolean
    verify_model: string | null
    verify_fps: number | null
    clips: number
    narration?: boolean // absent in older jobs: they used the audio if there was any
  }
  summary: string
  counts: Record<EngineSeverity, number>
  flows: { name: string; start_s: number | null; end_s: number | null; outcome: 'completed' | 'failed' | 'abandoned' | 'unclear'; note: string }[]
  issues: EngineIssue[]
  dismissed: EngineIssue[] // refuted on re-watch, kept for review
  timeline: { t_s: number; end_s: number | null; kind: 'action' | 'navigation' | 'state' | 'loading' | 'message' | 'other'; screen: string; text: string }[]
  speech: { id?: string; start_s: number; end_s: number | null; text: string }[] // id absent in older jobs
  open_questions: string[]
  warnings: string[]
  usage: {
    model: string
    verify_model: string | null
    calls: number
    tokens_in: number
    tokens_out: number
    cost_usd: number
    seconds: number
    upload_reused: boolean
    cached_steps: number
    by_stage: Record<string, EngineStageUsage>
  }
}
