import type {
  AnalysisResult,
  AnalyzeInput,
  Device,
  FocusArea,
  Issue,
  ProgressUpdate,
  Severity,
} from './types'

/**
 * Single integration point for the real pipeline. Replace the body of `analyzeVideo`
 * with upload + job polling (or a stream) and keep the signature.
 */
export async function analyzeVideo(
  input: AnalyzeInput,
  onProgress: (update: ProgressUpdate) => void,
  signal: AbortSignal,
): Promise<AnalysisResult> {
  return mockAnalyze(input, onProgress, signal)
}

const STAGES = [
  { stage: 'Uploading', weight: 20 },
  { stage: 'Extracting frames', weight: 20 },
  { stage: 'Detecting UI changes', weight: 20 },
  { stage: 'Analyzing', weight: 30 },
  { stage: 'Compiling report', weight: 10 },
]

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const t = setTimeout(resolve, ms)
    signal.addEventListener('abort', () => {
      clearTimeout(t)
      reject(new DOMException('Aborted', 'AbortError'))
    })
  })

type Template = {
  category: FocusArea
  severity: Severity
  title: string
  description: string
  fix: string
  devices?: Device[]
}

const TEMPLATES: Template[] = [
  {
    category: 'layout',
    severity: 'major',
    title: 'Horizontal overflow on content container',
    description: 'Content extends past the viewport edge, causing a horizontal scrollbar and clipped card on the right.',
    fix: 'Constrain the container with `max-width: 100%` and check for fixed-width children; add `min-width: 0` on flex children.',
    devices: ['mobile', 'tablet'],
  },
  {
    category: 'state',
    severity: 'critical',
    title: 'Submit button stays in loading state',
    description: 'After tapping submit the spinner never resolves although the next screen data appears to load.',
    fix: 'Ensure the loading flag is reset in a `finally` block and on unmount/navigation.',
  },
  {
    category: 'visual',
    severity: 'major',
    title: 'Modal renders beneath sticky header',
    description: 'Dialog overlay appears behind the sticky header; the close button is unreachable.',
    fix: 'Render the dialog in a portal and raise its z-index above the header stacking context.',
  },
  {
    category: 'perf',
    severity: 'major',
    title: 'Layout shift when images load',
    description: 'List items jump ~120px as thumbnails finish loading, moving the tap target under the finger.',
    fix: 'Reserve space with explicit width/height or `aspect-ratio` on image containers.',
  },
  {
    category: 'ux',
    severity: 'minor',
    title: 'No feedback after save',
    description: 'User saves settings and receives no confirmation; they tap save twice.',
    fix: 'Show an inline success state or toast and disable the button until changes are made.',
  },
  {
    category: 'a11y',
    severity: 'minor',
    title: 'Tap targets below 44px',
    description: 'Icon buttons in the toolbar are ~28px, causing mis-taps visible at this moment.',
    fix: 'Increase hit area to at least 44×44px using padding.',
    devices: ['mobile', 'tablet'],
  },
  {
    category: 'a11y',
    severity: 'minor',
    title: 'Focus ring not visible',
    description: 'Keyboard navigation moves focus but there is no visible indicator on the active element.',
    fix: 'Add a `:focus-visible` outline that meets 3:1 contrast.',
    devices: ['desktop'],
  },
  {
    category: 'copy',
    severity: 'info',
    title: 'Label truncated without tooltip',
    description: 'Navigation label is truncated with an ellipsis and the full text is not discoverable.',
    fix: 'Allow wrapping or expose the full label via `title`/tooltip.',
  },
  {
    category: 'visual',
    severity: 'minor',
    title: 'Flash of unstyled content on route change',
    description: 'Page briefly renders with default fonts and no spacing before styles apply.',
    fix: 'Preload critical CSS/fonts and avoid client-only style injection on navigation.',
  },
  {
    category: 'state',
    severity: 'major',
    title: 'Back navigation loses form input',
    description: 'Returning to the form via back gesture resets all fields entered earlier in the recording.',
    fix: 'Persist draft state in the URL or a store keyed to the route.',
  },
  {
    category: 'perf',
    severity: 'minor',
    title: 'Scroll jank in long list',
    description: 'Visible frame drops while scrolling the feed; content stutters for ~600ms.',
    fix: 'Virtualize the list and avoid layout reads inside scroll handlers.',
  },
  {
    category: 'layout',
    severity: 'minor',
    title: 'Content hidden behind on-screen keyboard',
    description: 'Input field remains under the keyboard after focus; the user scrolls manually.',
    fix: 'Use `scrollIntoView` on focus and account for `visualViewport` height.',
    devices: ['mobile', 'tablet'],
  },
]

function seeded(str: string) {
  let h = 2166136261
  for (let i = 0; i < str.length; i++) h = Math.imul(h ^ str.charCodeAt(i), 16777619)
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507)
    h = Math.imul(h ^ (h >>> 13), 3266489909)
    return ((h ^= h >>> 16) >>> 0) / 4294967296
  }
}

async function mockAnalyze(
  { file, meta, device, settings }: AnalyzeInput,
  onProgress: (u: ProgressUpdate) => void,
  signal: AbortSignal,
): Promise<AnalysisResult> {
  const started = performance.now()
  const speed = settings.depth === 'fast' ? 0.5 : settings.depth === 'thorough' ? 1.6 : 1
  let done = 0
  for (const { stage, weight } of STAGES) {
    const steps = 4
    for (let i = 0; i < steps; i++) {
      await sleep(((120 + Math.random() * 160) * speed), signal)
      done += weight / steps
      onProgress({ progress: Math.min(99, Math.round(done)), stage })
    }
  }

  const rand = seeded(file.name + file.size)
  const duration = Math.max(meta.duration, 5)
  const pool = TEMPLATES.filter(
    (t) => settings.focus.includes(t.category) && (!t.devices || t.devices.includes(device)),
  )
  const count = Math.min(pool.length, 3 + Math.floor(rand() * 5))
  const picked = [...pool].sort(() => rand() - 0.5).slice(0, count)

  const issues: Issue[] = picked
    .map((t, i) => {
      const start = +(rand() * duration * 0.9).toFixed(1)
      return {
        id: `${i}-${t.category}`,
        start,
        end: rand() > 0.5 ? +Math.min(duration, start + 1 + rand() * 4).toFixed(1) : undefined,
        severity: t.severity,
        category: t.category,
        title: t.title,
        description: t.description,
        reproSteps: settings.reproSteps
          ? ['Open the screen shown at this timestamp', 'Perform the interaction in the recording', 'Observe the result']
          : undefined,
        suggestedFix: settings.suggestFixes ? t.fix : undefined,
        region: {
          x: +(rand() * 0.5).toFixed(2),
          y: +(rand() * 0.6).toFixed(2),
          w: +(0.25 + rand() * 0.35).toFixed(2),
          h: +(0.1 + rand() * 0.25).toFixed(2),
        },
      }
    })
    .sort((a, b) => a.start - b.start)

  const fps = settings.sampling === 'auto' || settings.sampling === 'scene' ? 2 : Number(settings.sampling)
  const critical = issues.filter((i) => i.severity === 'critical').length

  return {
    summary: `Found ${issues.length} issue${issues.length === 1 ? '' : 's'} across ${settings.focus.length} focus areas${critical ? `, ${critical} critical` : ''}. Mock result — pipeline not connected.`,
    issues,
    framesAnalyzed: Math.round(duration * fps),
    elapsedMs: Math.round(performance.now() - started),
  }
}
