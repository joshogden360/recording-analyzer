'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Pause, Play } from 'lucide-react'
import { cn } from '@/lib/utils'
import { formatTime } from '@/lib/format'
import { severityDot, severityText } from '@/components/severity'
import { regionVisibleAt } from '@/components/video-player'
import type { AnalysisResult, Issue, TranscriptSegment, VideoMeta } from '@/lib/analysis/types'

/** What the reviewer last picked. Every track highlights what relates to it. */
export type Selection = { kind: 'issue'; id: string } | { kind: 'segment'; id: string } | { kind: 'frame'; t: number } | null

const FRAME = 1 / 30
const SPEEDS = [0.25, 0.5, 1, 2]
const NO_END_S = 2 // a segment or issue with no end lasts about this long
const NEAR_S = 0.5 // an issue is "at" a moment this close to its screenshot

const segEnd = (s: TranscriptSegment) => s.end ?? s.start + NO_END_S
const issueEnd = (i: Issue) => i.end ?? i.start + NO_END_S
const issueAt = (i: Issue, t: number) =>
  (t >= i.start - 0.05 && t <= issueEnd(i)) || (i.frameAt !== undefined && Math.abs(t - i.frameAt) <= NEAR_S)
const overlaps = (aStart: number, aEnd: number, bStart: number, bEnd: number) => aStart <= bEnd && aEnd >= bStart

/** Which items are tied to the selection, on each track. */
export function relatedTo(sel: Selection, issues: Issue[], transcript: TranscriptSegment[], frameTimes: number[], step: number) {
  const segments = new Set<string>()
  const issueIds = new Set<string>()
  const frames = new Set<number>()
  const framesIn = (from: number, to: number) =>
    frameTimes.forEach((t, i) => overlaps(t - step / 2, t + step / 2, from, to) && frames.add(i))
  if (sel?.kind === 'issue') {
    const issue = issues.find((i) => i.id === sel.id)
    if (issue) {
      issue.speechRefs?.forEach((id) => segments.add(id))
      issueIds.add(issue.id)
      framesIn(issue.frameAt ?? issue.start, issue.frameAt ?? issue.start)
    }
  } else if (sel?.kind === 'segment') {
    const seg = transcript.find((s) => s.id === sel.id)
    if (seg) {
      segments.add(seg.id)
      issues.filter((i) => i.speechRefs?.includes(seg.id)).forEach((i) => issueIds.add(i.id))
      framesIn(seg.start, segEnd(seg))
    }
  } else if (sel?.kind === 'frame') {
    transcript.filter((s) => sel.t >= s.start - 0.25 && sel.t <= segEnd(s) + 0.25).forEach((s) => segments.add(s.id))
    issues.filter((i) => issueAt(i, sel.t)).forEach((i) => issueIds.add(i.id))
    framesIn(sel.t, sel.t)
  }
  return { segments, issues: issueIds, frames }
}

type Thumb = { t: number; src?: string }

const once = (el: HTMLVideoElement, event: string) =>
  new Promise<void>((resolve) => {
    const done = () => {
      el.removeEventListener(event, done)
      resolve()
    }
    el.addEventListener(event, done)
    setTimeout(done, 4000)
  })

/** Thumbnails of the recording at evenly spaced times, each the frame a player shows at that time. */
function useFilmstrip(url: string | undefined, duration: number, count: number): Thumb[] {
  const [thumbs, setThumbs] = useState<Thumb[]>([])
  useEffect(() => {
    if (!url || !duration) return setThumbs([])
    let cancelled = false
    const times = Array.from({ length: count }, (_, i) => ((i + 0.5) * duration) / count)
    setThumbs(times.map((t) => ({ t })))
    const video = document.createElement('video')
    video.muted = true
    video.preload = 'auto'
    video.playsInline = true
    video.src = url
    const canvas = document.createElement('canvas')
    void (async () => {
      await once(video, 'loadeddata')
      for (const [i, t] of times.entries()) {
        if (cancelled) return
        video.currentTime = t
        await once(video, 'seeked')
        const w = 96
        canvas.width = w
        canvas.height = Math.max(1, Math.round((w * video.videoHeight) / (video.videoWidth || 1)))
        canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height)
        const src = canvas.toDataURL('image/jpeg', 0.6)
        setThumbs((prev) => prev.map((th, j) => (j === i ? { ...th, src } : th)))
      }
    })()
    return () => {
      cancelled = true
      video.removeAttribute('src')
      video.load()
    }
  }, [url, duration, count])
  return thumbs
}

function transcriptEmptyText(result: AnalysisResult): string {
  if (!result.audio?.present) return 'No narration: this recording has no audio track. Turn Narration on in Devices before recording.'
  if (!result.audio.used) return 'The audio was not used: narration was switched off for this analysis, or the track is silent.'
  return 'No speech was detected in the audio.'
}

export function ReviewViewport({
  ref,
  url,
  meta,
  result,
  issues,
  time,
  rate,
  selection,
  onTime,
  onRate,
  onSeek,
  onSelect,
}: {
  ref: React.RefObject<HTMLVideoElement | null>
  url?: string
  meta?: VideoMeta
  result: AnalysisResult
  issues: Issue[]
  time: number
  rate: number
  selection: Selection
  onTime: (t: number) => void
  onRate: (r: number) => void
  onSeek: (t: number) => void
  onSelect: (s: NonNullable<Selection>) => void
}) {
  const transcript = result.transcript ?? []
  const duration = meta?.duration || 1
  const ratio = meta && meta.width && meta.height ? meta.width / meta.height : 16 / 9
  const [playing, setPlaying] = useState(false)
  const axisRef = useRef<HTMLDivElement>(null)
  const [axisWidth, setAxisWidth] = useState(800)
  useEffect(() => {
    const el = axisRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setAxisWidth(el.clientWidth))
    ro.observe(el)
    setAxisWidth(el.clientWidth)
    return () => ro.disconnect()
  }, [])

  const count = Math.max(6, Math.min(40, Math.round(axisWidth / 84)))
  const thumbs = useFilmstrip(url, meta?.duration ?? 0, count)
  const step = duration / count
  const frameTimes = useMemo(() => thumbs.map((t) => t.t), [thumbs])
  const related = useMemo(
    () => relatedTo(selection, issues, transcript, frameTimes, step),
    [selection, issues, transcript, frameTimes, step],
  )

  const selectedIssue = selection?.kind === 'issue' ? issues.find((i) => i.id === selection.id) : undefined
  const region = selectedIssue && regionVisibleAt(selectedIssue, time) ? selectedIssue.region : undefined
  const nowSegments = transcript.filter((s) => time >= s.start - 0.25 && time <= segEnd(s) + 0.25)
  const nowIssues = issues.filter((i) => issueAt(i, time))
  const pct = (t: number) => `${Math.min(100, Math.max(0, (t / duration) * 100))}%`
  const enabled = !!url && !!meta

  // The frame the box was measured on, so the outline shows straight away.
  const pickIssue = (i: Issue) => {
    onSeek(i.regionAt ?? i.frameAt ?? i.start)
    onSelect({ kind: 'issue', id: i.id })
  }

  const seekFromAxis = (clientX: number) => {
    const rect = axisRef.current?.getBoundingClientRect()
    if (!rect || !enabled) return
    const t = Math.min(duration, Math.max(0, ((clientX - rect.left) / rect.width) * duration))
    onSeek(t)
    onSelect({ kind: 'frame', t })
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="review-viewport">
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Frame inspector: the selected frame, large, with the boxes that belong to it. */}
        <div className="flex h-[50vh] min-h-0 shrink-0 flex-col border-b lg:h-auto lg:w-[40%] lg:border-r lg:border-b-0">
          <div className="flex min-h-0 flex-1 items-center justify-center bg-muted/40 [container-type:size]">
            {url ? (
              <div className="relative" style={{ aspectRatio: ratio, width: `min(100cqw, calc(100cqh * ${ratio}))` }}>
                <video
                  ref={ref}
                  src={url}
                  playsInline
                  muted
                  className="size-full bg-background"
                  onTimeUpdate={(e) => onTime(e.currentTarget.currentTime)}
                  onSeeked={(e) => onTime(e.currentTarget.currentTime)}
                  onPlay={() => setPlaying(true)}
                  onPause={() => setPlaying(false)}
                />
                {region && selectedIssue && (
                  <div
                    className="pointer-events-none absolute border-2 border-destructive"
                    style={{ left: `${region.x * 100}%`, top: `${region.y * 100}%`, width: `${region.w * 100}%`, height: `${region.h * 100}%` }}
                    aria-hidden
                  >
                    <span className="absolute -top-5 left-0 bg-destructive px-1 font-mono text-[10px] whitespace-nowrap text-background">
                      {selectedIssue.title}
                    </span>
                  </div>
                )}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">No recording selected</p>
            )}
          </div>
          <div className="flex shrink-0 items-center justify-between gap-2 border-t px-2 py-1 font-mono text-xs text-muted-foreground">
            <div className="flex items-center gap-1">
              <button
                type="button"
                disabled={!enabled}
                onClick={() => onSeek(Math.max(0, time - FRAME))}
                className="p-1 hover:bg-muted hover:text-foreground disabled:opacity-40"
                aria-label="Previous frame"
              >
                <ChevronLeft className="size-3.5" aria-hidden />
              </button>
              <button
                type="button"
                disabled={!enabled}
                onClick={() => {
                  const v = typeof ref === 'object' ? ref.current : null
                  if (v) void (v.paused ? v.play() : v.pause())
                }}
                className="p-1 hover:bg-muted hover:text-foreground disabled:opacity-40"
                aria-label={playing ? 'Pause' : 'Play'}
              >
                {playing ? <Pause className="size-3.5" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
              </button>
              <button
                type="button"
                disabled={!enabled}
                onClick={() => onSeek(Math.min(duration, time + FRAME))}
                className="p-1 hover:bg-muted hover:text-foreground disabled:opacity-40"
                aria-label="Next frame"
              >
                <ChevronRight className="size-3.5" aria-hidden />
              </button>
              <span className="text-foreground tabular-nums">{formatTime(time)}</span>
              <span>/ {formatTime(meta?.duration ?? 0)}</span>
            </div>
            <div className="flex items-center gap-0.5" role="group" aria-label="Playback speed">
              {SPEEDS.map((s) => (
                <button
                  key={s}
                  type="button"
                  disabled={!enabled}
                  onClick={() => onRate(s)}
                  aria-pressed={rate === s}
                  className={cn('px-1.5 py-0.5 hover:text-foreground disabled:opacity-40', rate === s && 'bg-muted text-foreground')}
                >
                  {s}×
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* What is going on at this moment, then the issues and the transcript to pick from. */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col divide-y">
          <div className="max-h-[40%] shrink-0 overflow-y-auto px-3 py-2 text-sm" aria-label="At this moment">
            <p className="mb-1 font-mono text-xs text-muted-foreground">At {formatTime(time)}</p>
            <div className="flex flex-col gap-1.5">
              <div>
                <p className="text-xs text-muted-foreground">Said</p>
                {nowSegments.length ? (
                  nowSegments.map((s) => (
                    <p key={s.id} className="text-pretty">
                      “{s.text}”
                    </p>
                  ))
                ) : (
                  <p className="text-muted-foreground">{transcript.length ? 'Nothing being said.' : 'No transcript.'}</p>
                )}
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Issues here</p>
                {nowIssues.length ? (
                  nowIssues.map((i) => (
                    <button
                      key={i.id}
                      type="button"
                      onClick={() => pickIssue(i)}
                      className="flex w-full items-center gap-1.5 text-left hover:underline"
                    >
                      <span className={cn('size-1.5 shrink-0 rounded-full', severityDot[i.severity])} aria-hidden />
                      <span className={cn('font-mono text-[11px] uppercase', severityText[i.severity])}>{i.severity}</span>
                      <span className="truncate">{i.title}</span>
                    </button>
                  ))
                ) : (
                  <p className="text-muted-foreground">None.</p>
                )}
              </div>
              {selectedIssue && (
                <div className="border-t pt-1.5">
                  <p className="font-medium">{selectedIssue.title}</p>
                  <p className="text-pretty text-muted-foreground">{selectedIssue.description}</p>
                  {(selectedIssue.speechRefs ?? []).length > 0 && (
                    <ul className="mt-1 list-inside list-disc">
                      {transcript
                        .filter((s) => selectedIssue.speechRefs?.includes(s.id))
                        .map((s) => (
                          <li key={s.id} className="text-pretty">
                            <span className="font-mono text-xs text-muted-foreground">{formatTime(s.start)} </span>“{s.text}”
                          </li>
                        ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="flex min-h-0 flex-1 flex-col md:flex-row md:divide-x">
            <ol aria-label="Issues" className="min-h-24 min-w-0 flex-1 overflow-y-auto">
              {issues.map((i) => (
                <li key={i.id}>
                  <button
                    type="button"
                    aria-current={selection?.kind === 'issue' && selection.id === i.id}
                    onClick={() => pickIssue(i)}
                    className={cn(
                      'flex w-full items-center gap-2 border-b border-border/50 px-2 py-1 text-left text-xs hover:bg-muted/60',
                      selection?.kind === 'issue' && selection.id === i.id && 'bg-foreground/15',
                      related.issues.has(i.id) && !(selection?.kind === 'issue' && selection.id === i.id) && 'bg-foreground/10',
                    )}
                  >
                    <span className="font-mono tabular-nums">{formatTime(i.start)}</span>
                    <span className={cn('size-1.5 shrink-0 rounded-full', severityDot[i.severity])} aria-hidden />
                    <span className="truncate">{i.title}</span>
                    {(i.speechRefs ?? []).length > 0 && (
                      <span className="ml-auto shrink-0 font-mono text-[10px] text-muted-foreground" title="Linked transcript segments">
                        “{i.speechRefs?.length}
                      </span>
                    )}
                  </button>
                </li>
              ))}
              {issues.length === 0 && <li className="px-2 py-3 text-xs text-muted-foreground">No issues.</li>}
            </ol>
            <ol aria-label="Transcript" className="min-h-24 min-w-0 flex-1 overflow-y-auto">
              {transcript.map((s) => {
                const picked = selection?.kind === 'segment' && selection.id === s.id
                return (
                  <li key={s.id}>
                    <button
                      type="button"
                      aria-current={picked}
                      onClick={() => {
                        onSeek(s.start)
                        onSelect({ kind: 'segment', id: s.id })
                      }}
                      className={cn(
                        'flex w-full gap-2 border-b border-border/50 px-2 py-1 text-left text-xs hover:bg-muted/60',
                        picked && 'bg-foreground/15',
                        related.segments.has(s.id) && !picked && 'bg-foreground/10',
                        time >= s.start && time <= segEnd(s) && 'border-l-2 border-l-foreground',
                      )}
                    >
                      <span className="shrink-0 font-mono tabular-nums text-muted-foreground">{formatTime(s.start)}</span>
                      <span className="text-pretty">{s.text}</span>
                    </button>
                  </li>
                )
              })}
              {transcript.length === 0 && <li className="px-2 py-3 text-xs text-muted-foreground">{transcriptEmptyText(result)}</li>}
            </ol>
          </div>
        </div>
      </div>

      {/* One time axis for everything: frames, what was said, and the issues. */}
      <div className="shrink-0 border-t bg-card px-2 py-1.5" aria-label="Timeline">
        <div className="relative flex flex-col gap-1">
          <div
            ref={axisRef}
            className="relative flex h-12 cursor-pointer overflow-hidden bg-muted"
            role="slider"
            tabIndex={enabled ? 0 : -1}
            aria-label="Frames"
            aria-valuemin={0}
            aria-valuemax={Math.round(duration)}
            aria-valuenow={Math.round(time)}
            aria-valuetext={formatTime(time)}
            onClick={(e) => seekFromAxis(e.clientX)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowLeft') onSeek(Math.max(0, time - 1))
              if (e.key === 'ArrowRight') onSeek(Math.min(duration, time + 1))
            }}
          >
            {thumbs.map((th, i) => (
              <button
                key={i}
                type="button"
                tabIndex={-1}
                aria-label={`Frame at ${formatTime(th.t)}`}
                onClick={(e) => {
                  e.stopPropagation()
                  onSeek(th.t)
                  onSelect({ kind: 'frame', t: th.t })
                }}
                className={cn(
                  'h-full min-w-0 flex-1 overflow-hidden border-r border-background/60 bg-cover bg-center',
                  related.frames.has(i) && 'outline-2 -outline-offset-2 outline-foreground',
                )}
                style={th.src ? { backgroundImage: `url(${th.src})` } : undefined}
              />
            ))}
          </div>

          <div className="relative h-7 overflow-hidden bg-muted/60" aria-label="Transcript track">
            {transcript.map((s) => {
              const picked = selection?.kind === 'segment' && selection.id === s.id
              return (
                <button
                  key={s.id}
                  type="button"
                  title={`${formatTime(s.start)} ${s.text}`}
                  onClick={() => {
                    onSeek(s.start)
                    onSelect({ kind: 'segment', id: s.id })
                  }}
                  className={cn(
                    'absolute top-0.5 bottom-0.5 min-w-1 truncate border border-border bg-background px-1 text-left text-[10px] leading-5',
                    picked && 'bg-foreground text-background',
                    related.segments.has(s.id) && !picked && 'bg-foreground/30',
                  )}
                  style={{ left: pct(s.start), width: `${Math.max(0.4, ((segEnd(s) - s.start) / duration) * 100)}%` }}
                >
                  {s.text}
                </button>
              )
            })}
            {transcript.length === 0 && (
              <p className="px-2 text-[11px] leading-7 text-muted-foreground">{transcriptEmptyText(result)}</p>
            )}
          </div>

          <div className="relative h-5 overflow-hidden bg-muted/60" aria-label="Issue track">
            {issues.map((i) => {
              const picked = selection?.kind === 'issue' && selection.id === i.id
              return (
                <button
                  key={i.id}
                  type="button"
                  title={`${formatTime(i.start)} ${i.title}`}
                  aria-label={`Jump to ${i.title} at ${formatTime(i.start)}`}
                  onClick={() => pickIssue(i)}
                  className={cn(
                    'absolute top-1 bottom-1 min-w-1.5 opacity-80 hover:opacity-100',
                    severityDot[i.severity],
                    (picked || related.issues.has(i.id)) && 'opacity-100 outline-2 outline-foreground',
                  )}
                  style={{ left: pct(i.start), width: `${i.end ? ((i.end - i.start) / duration) * 100 : 0}%` }}
                />
              )
            })}
          </div>

          {enabled && (
            <div
              className="pointer-events-none absolute top-0 bottom-0 w-px bg-foreground"
              style={{ left: pct(time) }}
              aria-hidden
            />
          )}
        </div>
      </div>
    </div>
  )
}
