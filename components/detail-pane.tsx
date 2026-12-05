'use client'

import { useEffect, useRef, useState } from 'react'
import { Copy } from 'lucide-react'
import { cn } from '@/lib/utils'
import { formatTime } from '@/lib/format'
import { VideoPlayer, issueActiveAt } from '@/components/video-player'
import { ReviewViewport, type Selection } from '@/components/review-viewport'
import { severityDot, severityText } from '@/components/severity'
import { issueToMarkdown } from '@/lib/analysis/export'
import { FOCUS_AREAS, SEVERITIES, type Issue, type Severity, type VideoItem } from '@/lib/analysis/types'

const isTyping = (el: EventTarget | null) =>
  el instanceof HTMLElement && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))
const categoryLabel = (id: string) => FOCUS_AREAS.find((f) => f.id === id)?.label ?? id
const th = 'sticky top-0 z-10 border-r border-b bg-muted px-2 py-1 text-left text-xs font-medium whitespace-nowrap last:border-r-0'

function emptyMessage(item: VideoItem | null) {
  if (!item) return 'Select a recording above.'
  if (!item.meta && item.status !== 'error') return 'Reading video metadata…'
  if (item.status === 'running') return `Analyzing — ${item.stage ?? 'working'} (${item.progress}%)`
  if (item.status === 'error') return item.error ?? 'Analysis failed.'
  if (item.status === 'ready') return 'Not analyzed yet. Press Analyze or double-click the row.'
  return 'No issues match the current filter.'
}

export function DetailPane({
  item,
  onChange,
}: {
  item: VideoItem | null
  onChange: (patch: Partial<VideoItem>) => void
}) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const [time, setTime] = useState(0)
  const [rate, setRate] = useState(1)
  const [activeId, setActiveId] = useState<string | null>(null)
  const [hidden, setHidden] = useState<Severity[]>([])
  const [category, setCategory] = useState('all')
  const [mode, setMode] = useState<'review' | 'table'>('review')
  const [selection, setSelection] = useState<Selection>(null)

  const issues = item?.result?.issues ?? []
  const transcript = item?.result?.transcript ?? []
  const hasResult = item?.status === 'done' && !!item.result
  const visible = issues.filter((i) => !hidden.includes(i.severity) && (category === 'all' || i.category === category))
  const activeIssue = issues.find((i) => i.id === activeId)
  const counts = Object.fromEntries(SEVERITIES.map((s) => [s, issues.filter((i) => i.severity === s).length]))

  const seek = (t: number) => {
    const v = videoRef.current
    if (!v) return
    v.pause()
    v.currentTime = t
    setTime(t)
  }
  const selectIssue = (issue: Issue) => {
    setActiveId(issue.id)
    setSelection({ kind: 'issue', id: issue.id })
    // Land on the frame the box was measured on, so the outline is visible straight away.
    seek(issue.regionAt ?? issue.frameAt ?? issue.start)
  }
  // Picks from the review viewport's tracks. They seek themselves; this keeps the issue selection in step.
  const select = (s: NonNullable<Selection>) => {
    setSelection(s)
    setActiveId(s.kind === 'issue' ? s.id : null)
  }

  const keyState = useRef({ visible, activeId, time, transcript })
  keyState.current = { visible, activeId, time, transcript }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey) return
      const { visible, activeId, time, transcript } = keyState.current
      const v = videoRef.current
      if ((e.key === '[' || e.key === ']') && v && transcript.length) {
        e.preventDefault()
        const here = transcript.findIndex((s) => s.start > time + 0.05)
        const idx = e.key === ']' ? (here === -1 ? transcript.length - 1 : here) : Math.max(0, (here === -1 ? transcript.length : here) - 2)
        const seg = transcript[idx]
        v.pause()
        v.currentTime = seg.start
        setSelection({ kind: 'segment', id: seg.id })
        setActiveId(null)
      }
      if ((e.key === ',' || e.key === '.') && v) {
        e.preventDefault()
        v.pause()
        v.currentTime = Math.max(0, time + (e.key === '.' ? 1 / 30 : -1 / 30))
        setSelection({ kind: 'frame', t: v.currentTime })
      }
      if ((e.key === 'j' || e.key === 'k') && visible.length) {
        e.preventDefault()
        const idx = visible.findIndex((i) => i.id === activeId)
        const next = visible[e.key === 'j' ? Math.min(visible.length - 1, idx + 1) : Math.max(0, idx - 1)]
        setActiveId(next.id)
        setSelection({ kind: 'issue', id: next.id })
        if (v) {
          v.pause()
          v.currentTime = next.regionAt ?? next.frameAt ?? next.start
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    if (videoRef.current) videoRef.current.playbackRate = rate
  }, [rate])

  return (
    <section aria-label="Selected recording" className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b bg-card px-2 py-1">
        <h2 className="max-w-[40%] shrink-0 truncate text-sm font-medium" title={item?.file.name}>
          {item?.file.name ?? 'No selection'}
        </h2>
        <label className="flex min-w-0 flex-1 items-center gap-2">
          <span className="shrink-0 text-xs text-muted-foreground">Notes</span>
          <input
            value={item?.notes ?? ''}
            disabled={!item || item.status === 'running'}
            onChange={(e) => onChange({ notes: e.target.value })}
            placeholder="Expected vs actual, steps, build…"
            className="h-7 min-w-0 flex-1 border bg-background px-2 text-sm placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:opacity-50"
          />
        </label>
        <div role="group" aria-label="View" className="flex shrink-0 text-xs">
          {(['review', 'table'] as const).map((m) => (
            <button
              key={m}
              type="button"
              aria-pressed={mode === m}
              onClick={() => setMode(m)}
              className={cn('border px-2 py-1 first:border-r-0', mode === m ? 'bg-muted text-foreground' : 'text-muted-foreground hover:text-foreground')}
            >
              {m === 'review' ? 'Review' : 'Table'}
            </button>
          ))}
        </div>
      </div>

      {mode === 'review' && hasResult && item?.result ? (
        <ReviewViewport
          ref={videoRef}
          url={item.url}
          meta={item.meta}
          result={item.result}
          issues={visible}
          time={time}
          rate={rate}
          selection={selection}
          onTime={setTime}
          onRate={setRate}
          onSeek={seek}
          onSelect={select}
        />
      ) : (
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="flex h-[60vh] shrink-0 flex-col border-b lg:h-auto lg:w-[42%] lg:border-r lg:border-b-0">
          <VideoPlayer
            ref={videoRef}
            url={item?.url}
            meta={item?.meta}
            issues={visible}
            activeIssue={activeIssue}
            time={time}
            rate={rate}
            onTime={setTime}
            onRate={setRate}
            onSeek={seek}
            onSelectIssue={selectIssue}
          />
        </div>

        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <div className="flex shrink-0 flex-wrap items-center gap-1 border-b px-2 py-1">
            <div role="group" aria-label="Filter severity" className="flex gap-1">
              {SEVERITIES.map((s) => {
                const on = !hidden.includes(s)
                return (
                  <button
                    key={s}
                    type="button"
                    disabled={!hasResult}
                    aria-pressed={on}
                    onClick={() => setHidden((h) => (on ? [...h, s] : h.filter((x) => x !== s)))}
                    className={cn(
                      'flex items-center gap-1.5 border px-1.5 py-0.5 font-mono text-[11px] uppercase disabled:opacity-40',
                      on ? severityText[s] : 'text-muted-foreground line-through',
                    )}
                  >
                    <span className={cn('size-1.5 rounded-full', severityDot[s])} aria-hidden />
                    {s} {hasResult ? counts[s] : '–'}
                  </button>
                )
              })}
            </div>
            <select
              aria-label="Filter category"
              value={category}
              disabled={!hasResult}
              onChange={(e) => setCategory(e.target.value)}
              className="ml-auto h-6 border bg-background px-1 text-xs disabled:opacity-40"
            >
              <option value="all">All categories</option>
              {FOCUS_AREAS.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.label}
                </option>
              ))}
            </select>
          </div>

          <div className="min-h-32 flex-1 overflow-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr>
                  <th className={cn(th, 'w-4 px-1')}>
                    <span className="sr-only">Playing</span>
                  </th>
                  <th className={th}>Time</th>
                  <th className={th}>Severity</th>
                  <th className={th}>Category</th>
                  <th className={cn(th, 'w-full')}>Issue</th>
                </tr>
              </thead>
              <tbody>
                {hasResult &&
                  visible.map((issue) => {
                    const active = issue.id === activeId
                    const now = issueActiveAt(issue, time)
                    return (
                      <tr
                        key={issue.id}
                        aria-selected={active}
                        onClick={() => selectIssue(issue)}
                        className={cn(
                          'cursor-default border-b border-border/50',
                          active ? 'bg-foreground/15' : 'odd:bg-muted/30 hover:bg-muted/60',
                        )}
                      >
                        <td className="px-1 text-center" aria-hidden>
                          {now && <span className="inline-block size-1.5 rounded-full bg-foreground" />}
                        </td>
                        <td className="px-2 py-1 font-mono text-xs whitespace-nowrap tabular-nums">
                          {formatTime(issue.start)}
                        </td>
                        <td className={cn('px-2 py-1 font-mono text-[11px] uppercase', severityText[issue.severity])}>
                          {issue.severity}
                        </td>
                        <td className="px-2 py-1 text-xs whitespace-nowrap text-muted-foreground">
                          {categoryLabel(issue.category)}
                        </td>
                        <td className="max-w-0 truncate px-2 py-1" title={issue.title}>
                          <button type="button" className="text-left focus-visible:underline focus-visible:outline-none">
                            {issue.title}
                          </button>
                        </td>
                      </tr>
                    )
                  })}
                {(!hasResult || visible.length === 0) && (
                  <tr>
                    <td
                      colSpan={5}
                      className={cn(
                        'px-2 py-6 text-center text-sm',
                        item?.status === 'error' ? 'text-destructive' : 'text-muted-foreground',
                      )}
                      role={item?.status === 'running' ? 'status' : undefined}
                    >
                      {hasResult && issues.length === 0 ? 'No issues found.' : emptyMessage(item)}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="h-40 shrink-0 overflow-y-auto border-t bg-card px-3 py-2 text-sm leading-relaxed">
            {activeIssue ? (
              <div className="flex flex-col gap-2">
                <div className="flex items-start justify-between gap-2">
                  <p className="font-medium">
                    <span className="font-mono text-xs text-muted-foreground">
                      {formatTime(activeIssue.start)}
                      {activeIssue.end ? `–${formatTime(activeIssue.end)}` : ''}{' '}
                    </span>
                    {activeIssue.title}
                  </p>
                  <button
                    type="button"
                    onClick={() => navigator.clipboard.writeText(issueToMarkdown(activeIssue, item?.file.name, transcript))}
                    className="flex shrink-0 items-center gap-1 px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <Copy className="size-3" aria-hidden />
                    Copy
                  </button>
                </div>
                <p className="text-pretty">{activeIssue.description}</p>
                {activeIssue.reproSteps?.length ? (
                  <div>
                    <p className="text-xs text-muted-foreground">Repro</p>
                    <ol className="list-inside list-decimal">
                      {activeIssue.reproSteps.map((s, i) => (
                        <li key={i}>{s}</li>
                      ))}
                    </ol>
                  </div>
                ) : null}
                {activeIssue.suggestedFix && (
                  <div>
                    <p className="text-xs text-muted-foreground">Suggested fix</p>
                    <p className="text-pretty">{activeIssue.suggestedFix}</p>
                  </div>
                )}
              </div>
            ) : (
              <p className="text-muted-foreground">
                {hasResult ? item?.result?.summary : 'Issue details appear here.'}
              </p>
            )}
          </div>
        </div>
      </div>
      )}
    </section>
  )
}
