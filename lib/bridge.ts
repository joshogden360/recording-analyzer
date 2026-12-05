export type DeviceKind = 'android' | 'ios' | 'browser'

export type BridgeDevice = {
  id: string
  kind: DeviceKind
  name: string
  os: string | null
  state: string
}

export type Toolchain = { adb: boolean; simctl: boolean; chrome: boolean }

type TauriChannel<T> = { onmessage: (message: T) => void }
type TauriCore = {
  invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>
  Channel: new <T>() => TauriChannel<T>
}

declare global {
  interface Window {
    __TAURI__?: { core: TauriCore }
  }
}

/** The Rust bridge only exists inside the desktop app (withGlobalTauri). */
export function getBridge(): TauriCore | null {
  if (typeof window === 'undefined') return null
  return window.__TAURI__?.core ?? null
}

function core(): TauriCore {
  const b = getBridge()
  if (!b) throw new Error('Desktop bridge unavailable')
  return b
}

export const fetchToolchain = () => core().invoke<Toolchain>('toolchain')
export const fetchDevices = () => core().invoke<BridgeDevice[]>('list_devices')

export async function startStream(
  kind: DeviceKind,
  deviceId: string,
  fps: number,
  onFrame: (png: ArrayBuffer) => void,
): Promise<number> {
  const c = core()
  const channel = new c.Channel<ArrayBuffer>()
  channel.onmessage = onFrame
  return c.invoke<number>('stream_start', { kind, deviceId, fps, onFrame: channel })
}

export const stopStream = (streamId: number) => core().invoke<void>('stream_stop', { streamId })
export const nativeScreenshot = (kind: DeviceKind, deviceId: string) =>
  core().invoke<ArrayBuffer>('screenshot', { kind, deviceId })
export const nativeRecordStart = (kind: DeviceKind, deviceId: string) =>
  core().invoke<void>('record_start', { kind, deviceId })
export const nativeRecordStop = (deviceId: string) => core().invoke<ArrayBuffer>('record_stop', { deviceId })

/** Starts the app's own Chrome (dedicated profile, debug port on localhost) if it is not already running. */
export const launchBrowser = (url?: string) => core().invoke<void>('launch_browser', { url })
