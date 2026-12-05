'use client'

import { useEffect, useRef, useState } from 'react'
import useSWR, { useSWRConfig } from 'swr'
import { Camera, Circle, Globe, Monitor, Radio, Square, X } from 'lucide-react'
import {
  fetchDevices,
  fetchToolchain,
  getBridge,
  launchBrowser,
  nativeRecordStart,
  nativeRecordStop,
  nativeScreenshot,
  startStream,
  stopStream,
  type BridgeDevice,
  type DeviceKind,
  type Toolchain,
} from '@/lib/bridge'
import { StreamRecorder, captureWindow, saveBlob, stamp, videoFrameToPng } from '@/lib/capture'
import { formatTime } from '@/lib/format'

type SlotDef = { key: string; label: string; kind: DeviceKind | null }

const SLOTS: SlotDef[] = [
  { key: 'android', label: 'Android', kind: 'android' },
  { key: 'ios', label: 'iOS Simulator', kind: 'ios' },
  { key: 'browser', label: 'Browser', kind: 'browser' },
]

type Source =
  | { type: 'none' }
  | { type: 'window'; stream: MediaStream }
  | { type: 'native'; deviceId: string; streamId: number }

const btn =
  'flex h-7 shrink-0 items-center gap-1 rounded px-1.5 text-xs hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-35'

export function DevicesPanel({ onCapture }: { onCapture: (file: File) => void }) {
  const hasBridge = getBridge() !== null
  const { data: toolchain } = useSWR<Toolchain>(hasBridge ? 'toolchain' : null, fetchToolchain)
  const { data: devices = [] } = useSWR<BridgeDevice[]>(hasBridge ? 'devices' : null, fetchDevices, {
    refreshInterval: 3000,
  })

  const bridgeLabel = !hasBridge
    ? 'browser · window capture only'
    : `desktop · adb ${toolchain?.adb ? 'ok' : 'missing'} · simctl ${toolchain?.simctl ? 'ok' : 'n/a'} · chrome ${toolchain?.chrome ? 'ok' : 'missing'}`

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-9 shrink-0 items-center justify-between gap-2 border-b px-3">
        <h2 className="text-sm font-semibold">Devices</h2>
        <span className="truncate font-mono text-xs text-muted-foreground" title="Device bridge">
          {bridgeLabel}
        </span>
      </div>
      {/* Panes keep a floor height and the stack scrolls, rather than squeezing until their contents overlap. */}
      <div className="flex min-h-0 flex-1 flex-col divide-y overflow-y-auto min-[150rem]:flex-row min-[150rem]:divide-x min-[150rem]:divide-y-0">
        {SLOTS.map((slot) => (
          <DeviceSlot
            key={slot.key}
            slot={slot}
            hasBridge={hasBridge}
            toolAvailable={
              slot.kind === 'android'
                ? !!toolchain?.adb
                : slot.kind === 'ios'
                  ? !!toolchain?.simctl
                  : slot.kind === 'browser'
                    ? !!toolchain?.chrome
                    : false
            }
            devices={devices.filter((d) => d.kind === slot.kind)}
            onCapture={onCapture}
          />
        ))}
      </div>
    </div>
  )
}

function DeviceSlot({
  slot,
  hasBridge,
  toolAvailable,
  devices,
  onCapture,
}: {
  slot: SlotDef
  hasBridge: boolean
  toolAvailable: boolean
  devices: BridgeDevice[]
  onCapture: (file: File) => void
}) {
  const [source, setSource] = useState<Source>({ type: 'none' })
  const [pickedId, setPickedId] = useState('')
  const [frameUrl, setFrameUrl] = useState<string | null>(null)
  const [recordingSince, setRecordingSince] = useState<number | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const { mutate } = useSWRConfig()
  const videoRef = useRef<HTMLVideoElement>(null)
  const recorderRef = useRef<StreamRecorder | null>(null)
  const sourceRef = useRef(source)
  sourceRef.current = source

  const canNative = hasBridge && slot.kind !== null && toolAvailable
  const deviceId = pickedId || devices[0]?.id || ''

  useEffect(() => {
    if (recordingSince === null) return
    const t = setInterval(() => setElapsed((Date.now() - recordingSince) / 1000), 250)
    return () => clearInterval(t)
  }, [recordingSince])

  useEffect(() => {
    if (source.type === 'window' && videoRef.current) videoRef.current.srcObject = source.stream
  }, [source])

  useEffect(() => () => teardown(sourceRef.current), [])

  useEffect(() => {
    if (!frameUrl) return
    return () => URL.revokeObjectURL(frameUrl)
  }, [frameUrl])

  function teardown(s: Source) {
    if (s.type === 'window') s.stream.getTracks().forEach((t) => t.stop())
    if (s.type === 'native') stopStream(s.streamId).catch(() => {})
  }

  async function disconnect() {
    if (recordingSince !== null) await stopRecording()
    teardown(source)
    setSource({ type: 'none' })
    setFrameUrl(null)
  }

  async function guard(fn: () => Promise<void>) {
    setError(null)
    setBusy(true)
    try {
      await fn()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const connectWindow = () =>
    guard(async () => {
      const stream = await captureWindow()
      teardown(source)
      stream.getVideoTracks()[0]?.addEventListener('ended', () => {
        recorderRef.current = null
        setRecordingSince(null)
        setSource({ type: 'none' })
      })
      setFrameUrl(null)
      setSource({ type: 'window', stream })
    })

  const connectNative = () =>
    guard(async () => {
      if (!slot.kind || !deviceId) return
      teardown(source)
      const mime = slot.kind === 'browser' ? 'image/jpeg' : 'image/png'
      const streamId = await startStream(slot.kind, deviceId, 6, (img) =>
        setFrameUrl(URL.createObjectURL(new Blob([img], { type: mime }))),
      )
      setSource({ type: 'native', deviceId, streamId })
    })

  const startRecording = () =>
    guard(async () => {
      if (source.type === 'window') recorderRef.current = new StreamRecorder(source.stream)
      else if (source.type === 'native' && slot.kind) await nativeRecordStart(slot.kind, source.deviceId)
      else return
      setElapsed(0)
      setRecordingSince(Date.now())
    })

  async function stopRecording() {
    await guard(async () => {
      let file: File | null = null
      if (source.type === 'window' && recorderRef.current) {
        const blob = await recorderRef.current.stop()
        const ext = blob.type.includes('mp4') ? 'mp4' : 'webm'
        file = new File([blob], `${slot.key}-${stamp()}.${ext}`, { type: blob.type })
      } else if (source.type === 'native') {
        const bytes = await nativeRecordStop(source.deviceId)
        file = new File([bytes], `${slot.key}-${stamp()}.mp4`, { type: 'video/mp4' })
      }
      recorderRef.current = null
      setRecordingSince(null)
      if (file) onCapture(file)
    })
  }

  const launchChrome = () =>
    guard(async () => {
      await launchBrowser()
      await mutate('devices')
    })

  const snapshot = () =>
    guard(async () => {
      if (source.type === 'window' && videoRef.current) {
        saveBlob(await videoFrameToPng(videoRef.current), `${slot.key}-${stamp()}.png`)
      } else if (source.type === 'native' && slot.kind) {
        const png = await nativeScreenshot(slot.kind, source.deviceId)
        saveBlob(new Blob([png], { type: 'image/png' }), `${slot.key}-${stamp()}.png`)
      }
    })

  const connected = source.type !== 'none'
  const recording = recordingSince !== null
  const emptyText = (() => {
    if (slot.kind === null) return 'Capture a browser tab or window.'
    if (!hasBridge) {
      return slot.kind === 'browser'
        ? 'Capture a browser tab or window, or run the desktop app to mirror Chrome.'
        : 'Capture the emulator window, or run the desktop app for adb/simctl live view.'
    }
    if (!toolAvailable) {
      if (slot.kind === 'browser') return 'Chrome not found. Install Chrome, or use Window to share a window.'
      return slot.kind === 'ios' ? 'simctl unavailable (macOS + Xcode only).' : 'adb not found on PATH.'
    }
    if (!devices.length) {
      if (slot.kind === 'browser') return 'No Chrome with remote debugging. Press Launch Chrome, or use Window.'
      return slot.kind === 'ios' ? 'No booted simulator.' : 'No emulator or device attached.'
    }
    return 'Select a device and press Live.'
  })()
  const sourceText =
    source.type === 'window'
      ? `window · ${source.stream.getVideoTracks()[0]?.getSettings().width ?? '?'}×${source.stream.getVideoTracks()[0]?.getSettings().height ?? '?'}`
      : source.type === 'native'
        ? slot.kind === 'browser'
          ? `chrome · ${source.deviceId.slice(0, 18)} · live`
          : `${slot.kind === 'ios' ? 'simctl' : 'adb'} · ${source.deviceId} · 6fps`
        : 'disconnected'

  return (
    <section aria-label={slot.label} className="flex min-h-72 min-w-0 flex-1 shrink-0 basis-0 flex-col overflow-hidden">
      <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-1 px-2 py-1">
        <span className="shrink-0 px-1 text-xs font-medium">{slot.label}</span>
        {slot.kind && hasBridge && (
          <select
            aria-label={`${slot.label} device`}
            value={deviceId}
            onChange={(e) => setPickedId(e.target.value)}
            disabled={!devices.length || recording}
            className="h-7 min-w-0 max-w-40 truncate rounded border bg-background px-1 font-mono text-xs disabled:opacity-35"
          >
            {!devices.length && <option value="">none</option>}
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
                {d.os ? ` (${d.os})` : ''}
              </option>
            ))}
          </select>
        )}
        <span className="flex-1" />
        {slot.kind === 'browser' && hasBridge && toolAvailable && !devices.length && (
          <button type="button" className={btn} onClick={launchChrome} disabled={busy} title="Start Chrome with remote debugging and its own profile">
            <Globe className="size-3.5" aria-hidden />
            Launch Chrome
          </button>
        )}
        {slot.kind && hasBridge && (
          <button type="button" className={btn} onClick={connectNative} disabled={!canNative || !deviceId || busy || recording}>
            <Radio className="size-3.5" aria-hidden />
            Live
          </button>
        )}
        <button type="button" className={btn} onClick={connectWindow} disabled={busy || recording} title="Share a window with the system picker">
          <Monitor className="size-3.5" aria-hidden />
          Window
        </button>
        {recording ? (
          <button type="button" className={`${btn} text-destructive`} onClick={stopRecording} disabled={busy}>
            <Square className="size-3.5 fill-current" aria-hidden />
            <span className="font-mono">{formatTime(elapsed)}</span>
          </button>
        ) : (
          <button type="button" className={btn} onClick={startRecording} disabled={!connected || busy} title="Record into the queue">
            <Circle className="size-3.5 fill-destructive text-destructive" aria-hidden />
            Rec
          </button>
        )}
        <button type="button" className={btn} onClick={snapshot} disabled={!connected || busy} title="Save PNG snapshot">
          <Camera className="size-3.5" aria-hidden />
          <span className="sr-only">Snapshot</span>
        </button>
        <button type="button" className={btn} onClick={disconnect} disabled={!connected || busy} title="Disconnect">
          <X className="size-3.5" aria-hidden />
          <span className="sr-only">Disconnect</span>
        </button>
      </div>

      <div className="relative flex min-h-40 flex-1 items-center justify-center overflow-hidden bg-background">
        {source.type === 'window' && (
          <video ref={videoRef} autoPlay muted playsInline className="size-full object-contain" />
        )}
        {source.type === 'native' &&
          (frameUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={frameUrl} alt={`${slot.label} live frame`} className="size-full object-contain" />
          ) : (
            <p className="text-xs text-muted-foreground">Waiting for first frame…</p>
          ))}
        {!connected && <p className="max-w-64 px-4 text-center text-xs text-pretty text-muted-foreground">{emptyText}</p>}
        {recording && (
          <span className="absolute top-2 left-2 rounded bg-destructive px-1.5 py-0.5 font-mono text-xs text-primary-foreground">
            REC
          </span>
        )}
      </div>

      <div className="flex h-6 shrink-0 items-center gap-2 border-t px-3 font-mono text-xs text-muted-foreground">
        <span className="truncate">{sourceText}</span>
        {error && (
          <span role="alert" className="ml-auto truncate text-destructive" title={error}>
            {error}
          </span>
        )}
      </div>
    </section>
  )
}
