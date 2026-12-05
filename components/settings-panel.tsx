import { cn } from '@/lib/utils'
import { DEFAULT_SETTINGS, FOCUS_AREAS, type Depth, type Sampling, type Settings } from '@/lib/analysis/types'

const PRESETS: { label: string; focus: Settings['focus'] }[] = [
  { label: 'Bugs', focus: ['visual', 'layout', 'state'] },
  { label: 'UX', focus: ['ux', 'a11y', 'copy'] },
  { label: 'All', focus: FOCUS_AREAS.map((f) => f.id) },
]

function Section({ title, children, action }: { title: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-2 border-b px-3 py-2.5">
      <div className="flex items-center justify-between">
        <h2 className="text-xs font-medium text-muted-foreground">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  )
}

function Segmented<T extends string>({
  name,
  value,
  options,
  onChange,
}: {
  name: string
  value: T
  options: { value: T; label: string }[]
  onChange: (v: T) => void
}) {
  return (
    <div role="radiogroup" aria-label={name} className="flex rounded-md border p-0.5">
      {options.map((o) => (
        <label
          key={o.value}
          className={cn(
            'flex-1 cursor-pointer rounded px-1.5 py-1 text-center text-xs transition-colors has-focus-visible:ring-2 has-focus-visible:ring-ring/50',
            value === o.value ? 'bg-foreground text-background' : 'text-muted-foreground hover:text-foreground',
          )}
        >
          <input
            type="radio"
            name={name}
            value={o.value}
            checked={value === o.value}
            onChange={() => onChange(o.value)}
            className="sr-only"
          />
          {o.label}
        </label>
      ))}
    </div>
  )
}

function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center justify-between gap-2 text-sm">
      {label}
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="size-4 accent-foreground"
      />
    </label>
  )
}

export function SettingsPanel({ settings, onChange }: { settings: Settings; onChange: (s: Settings) => void }) {
  const set = <K extends keyof Settings>(key: K, value: Settings[K]) => onChange({ ...settings, [key]: value })
  const toggleFocus = (id: Settings['focus'][number]) =>
    set('focus', settings.focus.includes(id) ? settings.focus.filter((f) => f !== id) : [...settings.focus, id])

  return (
    <div className="flex flex-col">
      <Section
        title="Focus"
        action={
          <div className="flex gap-1">
            {PRESETS.map((p) => (
              <button
                key={p.label}
                type="button"
                onClick={() => set('focus', p.focus)}
                className="rounded px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                {p.label}
              </button>
            ))}
          </div>
        }
      >
        <ul className="flex flex-col gap-1.5">
          {FOCUS_AREAS.map((f) => (
            <li key={f.id}>
              <label className="flex cursor-pointer items-start gap-2 text-sm" title={f.hint}>
                <input
                  type="checkbox"
                  checked={settings.focus.includes(f.id)}
                  onChange={() => toggleFocus(f.id)}
                  className="mt-0.5 size-4 accent-foreground"
                />
                {f.label}
              </label>
            </li>
          ))}
        </ul>
        {settings.focus.length === 0 && <p className="text-xs text-destructive">Select at least one focus area.</p>}
      </Section>

      <Section title="Frame sampling">
        <Segmented<Sampling>
          name="Frame sampling"
          value={settings.sampling}
          onChange={(v) => set('sampling', v)}
          options={[
            { value: 'auto', label: 'Auto' },
            { value: 'scene', label: 'Scene' },
            { value: '1', label: '1fps' },
            { value: '2', label: '2fps' },
            { value: '5', label: '5fps' },
          ]}
        />
      </Section>

      <Section title="Depth">
        <Segmented<Depth>
          name="Depth"
          value={settings.depth}
          onChange={(v) => set('depth', v)}
          options={[
            { value: 'fast', label: 'Fast' },
            { value: 'balanced', label: 'Balanced' },
            { value: 'thorough', label: 'Thorough' },
          ]}
        />
      </Section>

      <Section title="Output">
        <Toggle label="Repro steps" checked={settings.reproSteps} onChange={(v) => set('reproSteps', v)} />
        <Toggle label="Suggested fixes" checked={settings.suggestFixes} onChange={(v) => set('suggestFixes', v)} />
        <Toggle label="Frame captures" checked={settings.frameCaptures} onChange={(v) => set('frameCaptures', v)} />
        <Toggle label="Use narration" checked={settings.useNarration} onChange={(v) => set('useNarration', v)} />
      </Section>

      <Section title="Project context">
        <textarea
          value={settings.projectContext}
          onChange={(e) => set('projectContext', e.target.value)}
          rows={3}
          placeholder="App, stack, design system… applied to every video"
          className="w-full resize-y rounded-md border bg-transparent px-2 py-1.5 text-sm placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
        />
      </Section>

      <Section title="Behavior">
        <Toggle label="Analyze on drop" checked={settings.autoRun} onChange={(v) => set('autoRun', v)} />
        <button
          type="button"
          onClick={() => onChange(DEFAULT_SETTINGS)}
          className="self-start text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
        >
          Reset to defaults
        </button>
      </Section>
    </div>
  )
}
