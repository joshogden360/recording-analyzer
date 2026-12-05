export type Device = 'mobile' | 'tablet' | 'desktop'
export type DeviceSetting = 'auto' | Device

export const FOCUS_AREAS = [
  { id: 'visual', label: 'Visual bugs', hint: 'Glitches, clipping, z-index, broken assets' },
  { id: 'layout', label: 'Layout / responsive', hint: 'Overflow, misalignment, breakpoints' },
  { id: 'state', label: 'Interaction / state', hint: 'Wrong state, unresponsive taps, flicker' },
  { id: 'ux', label: 'UX friction', hint: 'Confusing flows, dead ends, extra steps' },
  { id: 'a11y', label: 'Accessibility', hint: 'Contrast, target size, focus visibility' },
  { id: 'perf', label: 'Performance', hint: 'Jank, long loads, layout shift' },
  { id: 'copy', label: 'Copy / text', hint: 'Truncation, typos, i18n overflow' },
] as const

export type FocusArea = (typeof FOCUS_AREAS)[number]['id']

export type Sampling = 'auto' | '1' | '2' | '5' | 'scene'
export type Depth = 'fast' | 'balanced' | 'thorough'

export type Settings = {
  focus: FocusArea[]
  sampling: Sampling
  depth: Depth
  reproSteps: boolean
  suggestFixes: boolean
  frameCaptures: boolean
  /** Use the narrator's words when the recording has audio. */
  useNarration: boolean
  autoRun: boolean
  projectContext: string
}

export const DEFAULT_SETTINGS: Settings = {
  focus: ['visual', 'layout', 'state', 'ux'],
  sampling: 'auto',
  depth: 'balanced',
  reproSteps: true,
  suggestFixes: true,
  frameCaptures: false,
  useNarration: true,
  autoRun: false,
  projectContext: '',
}

export type Severity = 'critical' | 'major' | 'minor' | 'info'
export const SEVERITIES: Severity[] = ['critical', 'major', 'minor', 'info']

export type Region = { x: number; y: number; w: number; h: number }

export type Issue = {
  id: string
  start: number
  end?: number
  severity: Severity
  category: FocusArea
  title: string
  description: string
  reproSteps?: string[]
  suggestedFix?: string
  region?: Region
  /** Second of the video the region was measured on; the box is only valid near it. */
  regionAt?: number
  /** Second of the issue's screenshot, whether or not a box was found on it. */
  frameAt?: number
  /** Ids of the transcript segments said during or about the issue. */
  speechRefs?: string[]
}

export type TranscriptSegment = {
  id: string
  start: number
  end?: number
  text: string
}

export type AnalysisResult = {
  summary: string
  issues: Issue[]
  /** What the narrator said, in time order. Empty when there was no narration (or it was switched off). */
  transcript?: TranscriptSegment[]
  /** present: the file has an audio track. used: the narration was heard by the analysis. */
  audio?: { present: boolean; used: boolean }
  framesAnalyzed: number
  elapsedMs: number
}

export type JobStatus = 'ready' | 'running' | 'done' | 'error'

export type VideoMeta = {
  width: number
  height: number
  duration: number
}

export type VideoItem = {
  id: string
  file: File
  url: string
  meta?: VideoMeta
  detectedDevice?: Device
  device: DeviceSetting
  notes: string
  status: JobStatus
  progress: number
  stage?: string
  error?: string
  result?: AnalysisResult
}

export type AnalyzeInput = {
  file: File
  meta: VideoMeta
  device: Device
  notes: string
  settings: Settings
}

export type ProgressUpdate = { progress: number; stage: string }
