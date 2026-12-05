export async function captureWindow(): Promise<MediaStream> {
  if (!navigator.mediaDevices?.getDisplayMedia) throw new Error('Screen capture is not supported here')
  try {
    return await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 30 }, audio: false })
  } catch (err) {
    throw new Error(captureErrorMessage(err))
  }
}

const inDesktopApp = () => typeof window !== 'undefined' && !!window.__TAURI__

/** A getDisplayMedia failure, said the way that is true for where the app is running. */
export function captureErrorMessage(err: unknown): string {
  if (!(err instanceof DOMException)) return err instanceof Error ? err.message : String(err)
  if (err.name === 'NotAllowedError') {
    return inDesktopApp()
      ? 'No window was shared. Pick one in the macOS dialog. If the dialog never appears, allow Screen Recording for this app in System Settings, Privacy & Security, then restart it. To mirror Chrome without the dialog, use Live.'
      : 'Capture was cancelled or blocked. In an embedded preview, open the app in its own tab.'
  }
  if (err.name === 'NotFoundError') return 'Nothing to capture was found.'
  if (err.name === 'NotSupportedError') return 'This webview cannot capture windows. Use Live with Chrome instead.'
  return err.message || err.name
}

const MIME_CANDIDATES = ['video/mp4;codecs=avc1', 'video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm']
const MIME_WITH_AUDIO = [
  'video/mp4;codecs=avc1,mp4a.40.2',
  'video/webm;codecs=vp9,opus',
  'video/webm;codecs=vp8,opus',
  ...MIME_CANDIDATES,
]

export function pickRecorderMime(withAudio = false): string {
  return (withAudio ? MIME_WITH_AUDIO : MIME_CANDIDATES).find((m) => MediaRecorder.isTypeSupported(m)) ?? ''
}

export class StreamRecorder {
  private recorder: MediaRecorder
  private chunks: Blob[] = []

  /** A stream that carries an audio track records it too, in step with the picture. */
  constructor(stream: MediaStream) {
    const mimeType = pickRecorderMime(stream.getAudioTracks().length > 0)
    this.recorder = new MediaRecorder(stream, mimeType ? { mimeType, videoBitsPerSecond: 8_000_000 } : undefined)
    this.recorder.ondataavailable = (e) => e.data.size && this.chunks.push(e.data)
    this.recorder.start(1000)
  }

  stop(): Promise<Blob> {
    return new Promise((resolve) => {
      this.recorder.onstop = () => resolve(new Blob(this.chunks, { type: this.recorder.mimeType || 'video/webm' }))
      if (this.recorder.state !== 'inactive') this.recorder.stop()
    })
  }
}

export function videoFrameToPng(video: HTMLVideoElement): Promise<Blob> {
  const canvas = document.createElement('canvas')
  canvas.width = video.videoWidth
  canvas.height = video.videoHeight
  canvas.getContext('2d')?.drawImage(video, 0, 0)
  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('Snapshot failed'))), 'image/png'),
  )
}

export function stamp(): string {
  return new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
}

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
