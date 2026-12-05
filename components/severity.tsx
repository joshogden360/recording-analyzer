import { cn } from '@/lib/utils'
import type { Severity } from '@/lib/analysis/types'

export const severityDot: Record<Severity, string> = {
  critical: 'bg-destructive',
  major: 'bg-warning',
  minor: 'bg-foreground/60',
  info: 'bg-muted-foreground/50',
}

export const severityText: Record<Severity, string> = {
  critical: 'text-destructive',
  major: 'text-warning',
  minor: 'text-foreground',
  info: 'text-muted-foreground',
}

export function SeverityBadge({ severity, className }: { severity: Severity; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 font-mono text-[11px] uppercase', severityText[severity], className)}>
      <span className={cn('size-1.5 rounded-full', severityDot[severity])} aria-hidden />
      {severity}
    </span>
  )
}
