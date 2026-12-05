'use client'

import { ChevronLeft, ChevronRight } from 'lucide-react'
import { cn } from '@/lib/utils'
import { formatTime } from '@/lib/format'
import { severityDot } from '@/components/severity'
import type { Issue, VideoMeta } from '@/lib/analysis/types'

const FRAME = 1 / 30
const SPEEDS = [0.25, 0.5, 1, 2]

// The box was measured on one screenshot (regionAt). The screen changes over the issue's span,
// so only draw it while the video is still on (about) that frame.
const REGION_WINDOW = 0.4

export const regionVisibleAt = (issue: Issue, t: number) =>
  !!issue.region && Math.abs(t - (issue.regionAt ?? issue.start)) <= REGION_WINDOW

export const issueActiveAt = (issue: Issue, t: number) =>
  t >= issue.start - 0.05 && t <= (issue.end ?? issue.start + 2)

export function VideoPlayer({
  ref,
  url,
  meta,
  issues,
  activeIssue,
  time,
  rate,
  onTime,
  onRate,
  onSeek,
  onSelectIssue,
}: {
  ref: React.RefObject<HTMLVideoElement | null>
  url?: string
  meta?: VideoMeta
  issues: Issue[]
  activeIssue?: Issue
  time: number
  rate: number
  onTime: (t: number) => void
  onRate: (r: number) => void
  onSeek: (t: number) => void
  onSelectIssue: (issue: Issue) => void
}) {
  const ratio = meta && meta.width && meta.height ? meta.width / meta.height : 16 / 9
  const duration = meta?.duration || 1
  const enabled = !!url && !!meta
  const region = activeIssue && regionVisibleAt(activeIssue, time) ? activeIssue.region : undefined

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Fixed-size stage; the video letterboxes inside so portrait and landscape never change the layout. */}
      <div className="flex min-h-0 flex-1 items-center justify-center bg-muted/40 [container-type:size]">
        {url ? (
          <div
            className="relative"
            style={{ aspectRatio: ratio, width: `min(100cqw, calc(100cqh * ${ratio}))` }}
          >
            <video
              ref={ref}
              src={url}
              controls
              playsInline
              muted
              className="size-full bg-background"
              onTimeUpdate={(e) => onTime(e.currentTarget.currentTime)}
              onSeeked={(e) => onTime(e.currentTarget.currentTime)}
            />
            {region && activeIssue && (
              <div
                className="pointer-events-none absolute border-2 border-destructive"
                style={{
                  left: `${region.x * 100}%`,
                  top: `${region.y * 100}%`,
                  width: `${region.w * 100}%`,
                  height: `${region.h * 100}%`,
                }}
                aria-hidden
              >
                <span className="absolute -top-5 left-0 bg-destructive px-1 font-mono text-[10px] whitespace-nowrap text-background">
                  {activeIssue.title}
                </span>
              </div>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No recording selected</p>
        )}
      </div>

      <div className="flex shrink-0 flex-col gap-1 border-t px-2 py-1.5">
        <div
          role="slider"
          tabIndex={enabled ? 0 : -1}
          aria-label="Issue timeline"
          aria-disabled={!enabled}
          aria-valuemin={0}
          aria-valuemax={Math.round(duration)}
          aria-valuenow={Math.round(time)}
          aria-valuetext={formatTime(time)}
          className={cn(
            'relative h-5 bg-muted focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none',
            enabled ? 'cursor-pointer' : 'opacity-50',
          )}
          onClick={(e) => {
            if (!enabled) return
            const rect = e.currentTarget.getBoundingClientRect()
            onSeek(((e.clientX - rect.left) / rect.width) * duration)
          }}
          onKeyDown={(e) => {
            if (!enabled) return
            if (e.key === 'ArrowLeft') onSeek(Math.max(0, time - 1))
            if (e.key === 'ArrowRight') onSeek(Math.min(duration, time + 1))
          }}
        >
          {issues.map((issue) => {
            const left = (issue.start / duration) * 100
            const width = issue.end ? ((issue.end - issue.start) / duration) * 100 : 0
            return (
              <button
                key={issue.id}
                type="button"
                title={`${formatTime(issue.start)} ${issue.title}`}
                aria-label={`Jump to ${issue.title} at ${formatTime(issue.start)}`}
                onClick={(e) => {
                  e.stopPropagation()
                  onSelectIssue(issue)
                }}
                className={cn(
                  'absolute top-1 bottom-1 min-w-1 opacity-75 hover:opacity-100',
                  severityDot[issue.severity],
                  activeIssue?.id === issue.id && 'opacity-100 outline-2 outline-foreground',
                )}
                style={{ left: `${left}%`, width: `${width}%` }}
              />
            )
          })}
          {enabled && (
            <div
              className="pointer-events-none absolute top-0 bottom-0 w-px bg-foreground"
              style={{ left: `${Math.min(100, (time / duration) * 100)}%` }}
              aria-hidden
            />
          )}
        </div>

        <div className="flex items-center justify-between gap-2 font-mono text-xs text-muted-foreground">
          <div className="flex items-center gap-1">
            <button
              type="button"
              disabled={!enabled}
              onClick={() => onSeek(Math.max(0, time - FRAME))}
              className="p-1 hover:bg-muted hover:text-foreground disabled:opacity-40"
              aria-label="Previous frame"
              title="Previous frame ( , )"
            >
              <ChevronLeft className="size-3.5" aria-hidden />
            </button>
            <span className="text-foreground tabular-nums">{formatTime(time)}</span>
            <span>/ {formatTime(meta?.duration ?? 0)}</span>
            <button
              type="button"
              disabled={!enabled}
              onClick={() => onSeek(Math.min(duration, time + FRAME))}
              className="p-1 hover:bg-muted hover:text-foreground disabled:opacity-40"
              aria-label="Next frame"
              title="Next frame ( . )"
            >
              <ChevronRight className="size-3.5" aria-hidden />
            </button>
          </div>
          <div className="flex items-center gap-0.5" role="group" aria-label="Playback speed">
            {SPEEDS.map((s) => (
              <button
                key={s}
                type="button"
                disabled={!enabled}
                onClick={() => onRate(s)}
                aria-pressed={rate === s}
                className={cn(
                  'px-1.5 py-0.5 hover:text-foreground disabled:opacity-40',
                  rate === s && 'bg-muted text-foreground',
                )}
              >
                {s}×
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
