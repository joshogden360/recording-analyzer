'use client'

import { cn } from '@/lib/utils'
import { formatBytes, formatTime } from '@/lib/format'
import type { DeviceSetting, VideoItem } from '@/lib/analysis/types'

const th = 'sticky top-0 z-10 border-r border-b bg-muted px-2 py-1 text-left text-xs font-medium whitespace-nowrap last:border-r-0'
const td = 'px-2 py-1 whitespace-nowrap'

function statusLabel(item: VideoItem) {
  if (!item.meta && item.status !== 'error') return 'Reading…'
  if (item.status === 'running') return item.stage ?? 'Analyzing'
  if (item.status === 'done') return 'Done'
  if (item.status === 'error') return 'Error'
  return 'Ready'
}

function ProgressCell({ item }: { item: VideoItem }) {
  const pct = item.status === 'done' ? 100 : item.status === 'running' ? item.progress : 0
  return (
    <div className="flex items-center gap-2">
      <div
        className="h-2 w-24 overflow-hidden bg-muted"
        role="progressbar"
        aria-label={`${item.file.name} progress`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div
          className={cn('h-full transition-[width]', item.status === 'error' ? 'bg-destructive' : 'bg-foreground')}
          style={{ width: `${item.status === 'error' ? 100 : pct}%` }}
        />
      </div>
      <span className="w-9 text-right tabular-nums">{pct}%</span>
    </div>
  )
}

export function QueueTable({
  items,
  selectedId,
  onSelect,
  onRun,
  onChange,
  onBrowse,
}: {
  items: VideoItem[]
  selectedId: string | null
  onSelect: (id: string) => void
  onRun: (item: VideoItem) => void
  onChange: (id: string, patch: Partial<VideoItem>) => void
  onBrowse: () => void
}) {
  const move = (delta: number) => {
    if (!items.length) return
    const idx = items.findIndex((i) => i.id === selectedId)
    const next = items[Math.min(items.length - 1, Math.max(0, idx + delta))]
    onSelect(next.id)
  }

  return (
    <div
      className="min-h-0 flex-1 overflow-auto focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none focus-visible:ring-inset"
      tabIndex={0}
      aria-label="Recordings table. Use arrow keys to change selection, Enter to analyze."
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return
        if (e.key === 'ArrowDown') (e.preventDefault(), move(1))
        if (e.key === 'ArrowUp') (e.preventDefault(), move(-1))
        if (e.key === 'Enter') {
          const sel = items.find((i) => i.id === selectedId)
          if (sel) onRun(sel)
        }
      }}
    >
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr>
            <th className={cn(th, 'w-8 text-right')}>#</th>
            <th className={th}>Name</th>
            <th className={th}>Device</th>
            <th className={th}>Resolution</th>
            <th className={th}>Length</th>
            <th className={th}>Size</th>
            <th className={th}>Status</th>
            <th className={th}>Progress</th>
            <th className={th}>Issues</th>
          </tr>
        </thead>
        <tbody className="font-mono text-xs">
          {items.map((item, i) => {
            const selected = item.id === selectedId
            const issues = item.result?.issues ?? []
            const critical = issues.filter((x) => x.severity === 'critical').length
            return (
              <tr
                key={item.id}
                aria-selected={selected}
                onClick={() => onSelect(item.id)}
                onDoubleClick={() => onRun(item)}
                className={cn(
                  'cursor-default border-b border-border/50',
                  selected ? 'bg-foreground/15' : 'odd:bg-muted/30 hover:bg-muted/60',
                )}
              >
                <td className={cn(td, 'text-right text-muted-foreground')}>{i + 1}</td>
                <td className={cn(td, 'max-w-72 truncate font-sans text-sm')} title={item.file.name}>
                  {item.file.name}
                </td>
                <td className={td}>
                  <select
                    aria-label={`Device for ${item.file.name}`}
                    value={item.device}
                    disabled={item.status === 'running'}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => onChange(item.id, { device: e.target.value as DeviceSetting })}
                    className="bg-transparent py-0.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:opacity-50"
                  >
                    <option value="auto">auto:{item.detectedDevice ?? '…'}</option>
                    <option value="mobile">mobile</option>
                    <option value="tablet">tablet</option>
                    <option value="desktop">desktop</option>
                  </select>
                </td>
                <td className={td}>{item.meta ? `${item.meta.width}×${item.meta.height}` : '—'}</td>
                <td className={td}>{item.meta ? formatTime(item.meta.duration, false) : '—'}</td>
                <td className={td}>{formatBytes(item.file.size)}</td>
                <td
                  className={cn(td, 'max-w-48 truncate', item.status === 'error' && 'text-destructive')}
                  title={item.error ?? statusLabel(item)}
                >
                  {statusLabel(item)}
                </td>
                <td className={td}>
                  <ProgressCell item={item} />
                </td>
                <td className={td}>
                  {item.status === 'done' ? (
                    <>
                      {issues.length}
                      {critical > 0 && <span className="text-destructive"> · {critical} crit</span>}
                    </>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </td>
              </tr>
            )
          })}
          {items.length === 0 && (
            <tr>
              <td colSpan={9} className="px-2 py-6 text-center font-sans text-sm text-muted-foreground">
                No recordings. Drop video files anywhere, paste, or{' '}
                <button type="button" onClick={onBrowse} className="text-foreground underline underline-offset-2">
                  browse
                </button>
                .
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
