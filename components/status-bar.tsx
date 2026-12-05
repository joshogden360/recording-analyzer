import type { Settings, VideoItem } from '@/lib/analysis/types'

const SAMPLING_LABEL: Record<Settings['sampling'], string> = {
  auto: 'auto',
  scene: 'scene',
  '1': '1fps',
  '2': '2fps',
  '5': '5fps',
}

export function StatusBar({ items, settings }: { items: VideoItem[]; settings: Settings }) {
  const running = items.filter((i) => i.status === 'running').length
  const done = items.filter((i) => i.status === 'done').length
  const issues = items.flatMap((i) => i.result?.issues ?? [])
  const critical = issues.filter((i) => i.severity === 'critical').length

  return (
    <footer className="flex shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t bg-card px-3 py-1 font-mono text-xs text-muted-foreground">
      <p role="status" aria-live="polite" className="flex gap-3">
        <span>{items.length} files</span>
        <span className={running ? 'text-foreground' : undefined}>{running} analyzing</span>
        <span>{done} done</span>
        <span>
          {issues.length} issues
          {critical > 0 && <span className="text-destructive"> ({critical} critical)</span>}
        </span>
      </p>
      <p className="flex gap-3">
        <span className={settings.focus.length ? undefined : 'text-destructive'}>focus:{settings.focus.length}</span>
        <span>sample:{SAMPLING_LABEL[settings.sampling]}</span>
        <span>depth:{settings.depth}</span>
        <span className="hidden md:inline">j/k issue · ,/. frame · ↑/↓ file</span>
      </p>
    </footer>
  )
}
