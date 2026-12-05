import { formatTime } from '@/lib/format'
import { FOCUS_AREAS, type Issue, type TranscriptSegment, type VideoItem } from './types'

const categoryLabel = (id: string) => FOCUS_AREAS.find((f) => f.id === id)?.label ?? id

export function issueToMarkdown(issue: Issue, fileName?: string, transcript: TranscriptSegment[] = []) {
  const range = issue.end ? `${formatTime(issue.start)}–${formatTime(issue.end)}` : formatTime(issue.start)
  const lines = [
    `### [${issue.severity.toUpperCase()}] ${issue.title}`,
    `- **When:** ${range}${fileName ? ` in \`${fileName}\`` : ''}`,
    `- **Category:** ${categoryLabel(issue.category)}`,
    '',
    issue.description,
  ]
  if (issue.reproSteps?.length) {
    lines.push('', '**Repro steps**', ...issue.reproSteps.map((s, i) => `${i + 1}. ${s}`))
  }
  if (issue.suggestedFix) lines.push('', '**Suggested fix**', issue.suggestedFix)
  const said = (issue.speechRefs ?? []).flatMap((id) => transcript.filter((s) => s.id === id))
  if (said.length) lines.push('', '**Said at the time**', ...said.map((s) => `- ${formatTime(s.start)} “${s.text}”`))
  return lines.join('\n')
}

export function reportToMarkdown(item: VideoItem) {
  const r = item.result
  if (!r) return ''
  const head = [
    `# ${item.file.name}`,
    '',
    r.summary,
    '',
    `${item.meta?.width}×${item.meta?.height} · ${item.device === 'auto' ? item.detectedDevice : item.device} · ${formatTime(item.meta?.duration ?? 0)} · ${r.issues.length} issues`,
    '',
  ]
  const transcript = r.transcript ?? []
  const tail = transcript.length
    ? ['## Narration transcript', transcript.map((s) => `- **${formatTime(s.start)}** ${s.text}`).join('\n')]
    : []
  return [...head, ...r.issues.map((i) => issueToMarkdown(i, undefined, transcript)), ...tail].join('\n\n')
}

export function reportToJson(item: VideoItem) {
  return JSON.stringify(
    {
      file: item.file.name,
      meta: item.meta,
      device: item.device === 'auto' ? item.detectedDevice : item.device,
      notes: item.notes || undefined,
      ...item.result,
    },
    null,
    2,
  )
}

export function download(filename: string, content: string, type: string) {
  const url = URL.createObjectURL(new Blob([content], { type }))
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}
