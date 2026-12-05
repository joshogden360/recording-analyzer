'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Clipboard,
  FileDown,
  FileJson,
  MonitorSmartphone,
  Play,
  PlayCircle,
  Plus,
  Square,
  Trash2,
  Upload,
} from 'lucide-react'
import { DevicesPanel } from '@/components/devices-panel'
import { QueueTable } from '@/components/queue-table'
import { SettingsPanel } from '@/components/settings-panel'
import { DetailPane } from '@/components/detail-pane'
import { StatusBar } from '@/components/status-bar'
import { analyzeVideo } from '@/lib/analysis/pipeline'
import { detectDevice, readVideoMeta } from '@/lib/analysis/device'
import { download, reportToJson, reportToMarkdown } from '@/lib/analysis/export'
import { DEFAULT_SETTINGS, type Settings, type VideoItem } from '@/lib/analysis/types'

const VIDEO_EXT = /\.(mp4|mov|webm|mkv|m4v|avi)$/i
const isVideo = (f: File) => f.type.startsWith('video/') || VIDEO_EXT.test(f.name)
const baseName = (name: string) => name.replace(/\.[^.]+$/, '')

function ToolButton({
  icon: Icon,
  label,
  onClick,
  disabled,
  kbd,
  pressed,
}: {
  icon: React.ComponentType<{ className?: string; 'aria-hidden'?: boolean }>
  label: string
  onClick: () => void
  disabled?: boolean
  kbd?: string
  pressed?: boolean
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-pressed={pressed}
      title={kbd ? `${label} (${kbd})` : label}
      className="aria-pressed:bg-muted flex h-8 shrink-0 items-center gap-1.5 rounded px-2 text-sm hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-35"
    >
      <Icon className="size-4" aria-hidden />
      {label}
    </button>
  )
}

const Divider = () => <span className="mx-1 h-5 w-px shrink-0 bg-border" aria-hidden />

export function Workbench() {
  const [items, setItems] = useState<VideoItem[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS)
  const [dragging, setDragging] = useState(false)
  const [devicesOpen, setDevicesOpen] = useState(false)
  useEffect(() => setDevicesOpen(window.matchMedia('(min-width: 1800px)').matches), [])
  const dragDepth = useRef(0)
  const fileInput = useRef<HTMLInputElement>(null)
  const controllers = useRef(new Map<string, AbortController>())
  const settingsRef = useRef(settings)
  settingsRef.current = settings

  const update = useCallback((id: string, patch: Partial<VideoItem>) => {
    setItems((prev) => prev.map((i) => (i.id === id ? { ...i, ...patch } : i)))
  }, [])

  const run = useCallback(
    async (item: VideoItem) => {
      if (!item.meta || item.status === 'running' || !settingsRef.current.focus.length) return
      const ctrl = new AbortController()
      controllers.current.set(item.id, ctrl)
      update(item.id, { status: 'running', progress: 0, stage: 'Queued', result: undefined, error: undefined })
      const device = item.device === 'auto' ? (item.detectedDevice ?? 'desktop') : item.device
      try {
        const result = await analyzeVideo(
          { file: item.file, meta: item.meta, device, notes: item.notes, settings: settingsRef.current },
          (p) => update(item.id, p),
          ctrl.signal,
        )
        update(item.id, { status: 'done', progress: 100, stage: undefined, result })
      } catch (err) {
        if (ctrl.signal.aborted) update(item.id, { status: 'ready', progress: 0, stage: undefined })
        else update(item.id, { status: 'error', error: err instanceof Error ? err.message : 'Analysis failed' })
      } finally {
        controllers.current.delete(item.id)
      }
    },
    [update],
  )

  const addFiles = useCallback(
    (list: FileList | File[]) => {
      const files = Array.from(list).filter(isVideo)
      if (!files.length) return
      const added: VideoItem[] = files.map((file) => ({
        id: crypto.randomUUID(),
        file,
        url: URL.createObjectURL(file),
        device: 'auto',
        notes: '',
        status: 'ready',
        progress: 0,
      }))
      setItems((prev) => [...prev, ...added])
      setSelectedId((cur) => cur ?? added[0].id)
      for (const item of added) {
        readVideoMeta(item.url)
          .then((meta) => {
            // Browser-pane captures are windows of a desktop browser, whatever shape the window has.
            const detectedDevice = item.file.name.startsWith('browser-') ? 'desktop' : detectDevice(meta)
            update(item.id, { meta, detectedDevice })
            if (settingsRef.current.autoRun) run({ ...item, meta, detectedDevice })
          })
          .catch(() => update(item.id, { status: 'error', error: 'Could not read video metadata' }))
      }
    },
    [run, update],
  )

  const cancel = useCallback((id: string) => controllers.current.get(id)?.abort(), [])

  const remove = useCallback((id: string) => {
    controllers.current.get(id)?.abort()
    setItems((prev) => {
      const idx = prev.findIndex((i) => i.id === id)
      const target = prev[idx]
      if (target) URL.revokeObjectURL(target.url)
      const next = prev.filter((i) => i.id !== id)
      setSelectedId((cur) => (cur === id ? ((next[idx] ?? next[idx - 1])?.id ?? null) : cur))
      return next
    })
  }, [])

  const canRun = settings.focus.length > 0
  const runnable = canRun ? items.filter((i) => i.meta && (i.status === 'ready' || i.status === 'error')) : []
  const runAll = useCallback(() => runnable.forEach(run), [runnable, run])

  const selected = items.find((i) => i.id === selectedId) ?? null
  const selRunning = selected?.status === 'running'
  const selDone = selected?.status === 'done' && !!selected.result

  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (e.clipboardData?.files.length) addFiles(e.clipboardData.files)
    }
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault()
        runAll()
      }
    }
    window.addEventListener('paste', onPaste)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('paste', onPaste)
      window.removeEventListener('keydown', onKey)
    }
  }, [addFiles, runAll])

  return (
    <div
      className="flex min-h-dvh flex-col lg:h-dvh"
      onDragEnter={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return
        dragDepth.current++
        setDragging(true)
      }}
      onDragLeave={() => {
        dragDepth.current = Math.max(0, dragDepth.current - 1)
        if (dragDepth.current === 0) setDragging(false)
      }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        dragDepth.current = 0
        setDragging(false)
        addFiles(e.dataTransfer.files)
      }}
    >
      <input
        ref={fileInput}
        type="file"
        accept="video/*"
        multiple
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          if (e.target.files) addFiles(e.target.files)
          e.target.value = ''
        }}
      />

      <header className="flex shrink-0 items-center gap-3 overflow-x-auto border-b bg-card px-2 py-1">
        <h1 className="shrink-0 px-1 text-sm font-semibold">Recording Analyzer</h1>
        <Divider />
        <div role="toolbar" aria-label="Actions" className="flex items-center gap-0.5">
          <ToolButton icon={Plus} label="Add" onClick={() => fileInput.current?.click()} />
          <Divider />
          <ToolButton
            icon={Play}
            label={selDone ? 'Re-run' : 'Analyze'}
            onClick={() => selected && run(selected)}
            disabled={!selected?.meta || selRunning || !canRun}
          />
          <ToolButton
            icon={PlayCircle}
            label={`Analyze all${runnable.length ? ` (${runnable.length})` : ''}`}
            onClick={runAll}
            disabled={!runnable.length}
            kbd="⌘↵"
          />
          <ToolButton icon={Square} label="Stop" onClick={() => selected && cancel(selected.id)} disabled={!selRunning} />
          <ToolButton icon={Trash2} label="Remove" onClick={() => selected && remove(selected.id)} disabled={!selected} />
          <Divider />
          <ToolButton
            icon={Clipboard}
            label="Copy MD"
            disabled={!selDone}
            onClick={() => selected && navigator.clipboard.writeText(reportToMarkdown(selected))}
          />
          <ToolButton
            icon={FileDown}
            label=".md"
            disabled={!selDone}
            onClick={() =>
              selected && download(`${baseName(selected.file.name)}.md`, reportToMarkdown(selected), 'text/markdown')
            }
          />
          <ToolButton
            icon={FileJson}
            label=".json"
            disabled={!selDone}
            onClick={() =>
              selected &&
              download(`${baseName(selected.file.name)}.json`, reportToJson(selected), 'application/json')
            }
          />
          <Divider />
          <ToolButton
            icon={MonitorSmartphone}
            label="Devices"
            pressed={devicesOpen}
            onClick={() => setDevicesOpen((v) => !v)}
          />
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <aside
          aria-label="Analysis settings"
          className="order-last shrink-0 border-t bg-card lg:order-first lg:w-64 lg:overflow-y-auto lg:border-t-0 lg:border-r"
        >
          <SettingsPanel settings={settings} onChange={setSettings} />
        </aside>

        <main className="flex min-w-0 flex-1 flex-col">
          <section aria-label="Recordings" className="flex h-64 shrink-0 flex-col border-b lg:h-[38%]">
            <QueueTable
              items={items}
              selectedId={selectedId}
              onSelect={setSelectedId}
              onRun={run}
              onChange={update}
              onBrowse={() => fileInput.current?.click()}
            />
          </section>
          <DetailPane
            key={selected?.id ?? 'none'}
            item={selected}
            onChange={(patch) => selected && update(selected.id, patch)}
          />
        </main>

        {devicesOpen && (
          <aside
            aria-label="Devices"
            className="flex h-[80dvh] shrink-0 flex-col border-t bg-card lg:h-auto lg:w-96 lg:border-t-0 lg:border-l min-[150rem]:w-[960px] min-[200rem]:w-[1320px]"
          >
            <DevicesPanel onCapture={(file) => addFiles([file])} />
          </aside>
        )}
      </div>

      <StatusBar items={items} settings={settings} />

      {dragging && (
        <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-background/80 p-6">
          <div className="flex size-full flex-col items-center justify-center gap-2 border-2 border-dashed border-foreground/40">
            <Upload className="size-6" aria-hidden />
            <p className="text-sm font-medium">Drop to add recordings</p>
          </div>
        </div>
      )}
    </div>
  )
}
