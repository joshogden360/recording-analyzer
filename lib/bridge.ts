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
  invoke: <T>(
    cmd: string,
    args?: Record<string, unknown> | ArrayBuffer | Uint8Array,
    options?: { headers?: Record<string, string> },
  ) => Promise<T>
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
/** Resolves with when the first video frame was captured, in ms since the Unix epoch. */
export const nativeRecordStart = (kind: DeviceKind, deviceId: string) =>
  core().invoke<number>('record_start', { kind, deviceId })

/** A narration to put into the MP4: where `saveAudio` kept it, and when its microphone started (epoch ms). */
export type NarrationFile = { audioPath: string; audioStartedMs: number }

export const nativeRecordStop = (deviceId: string, narration?: NarrationFile) =>
  core().invoke<ArrayBuffer>('record_stop', { deviceId, ...narration })

/** Hands the page's recorded narration to the desktop side; resolves with its path. */
export const saveAudio = (bytes: ArrayBuffer, ext: string) =>
  core().invoke<string>('save_audio', new Uint8Array(bytes), { headers: { 'x-audio-ext': ext } })

/** Test hook: the name of the file in RA_NARRATION_FILE, if the desktop app was started with one. */
export const narrationTestFile = () => core().invoke<string | null>('narration_test_file')
export const readNarrationTest = () => core().invoke<ArrayBuffer>('read_narration_test')

/** Starts the app's own Chrome (dedicated profile, debug port on localhost) if it is not already running. */
export const launchBrowser = (url?: string) => core().invoke<void>('launch_browser', { url })
