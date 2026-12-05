/**
 * Narration for recordings: the tester's voice, captured on the host and muxed into the MP4.
 *
 * Off: no audio track. Microphone: getUserMedia. File: a test hook (the desktop app started with
 * RA_NARRATION_FILE) that plays an audio file into the same recorder in place of the microphone, so
 * muxing and analysis can be tried without speaking or a privacy prompt.
 */
export type NarrationMode = 'off' | 'mic' | 'file'
export type NarrationSettings = { mode: NarrationMode; deviceId: string }

export const DEFAULT_NARRATION: NarrationSettings = { mode: 'off', deviceId: '' }
const STORAGE_KEY = 'recording-analyzer.narration'

export function loadNarration(): NarrationSettings {
  try {
    const raw = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null') as Partial<NarrationSettings> | null
    const mode = raw?.mode === 'mic' || raw?.mode === 'file' ? raw.mode : 'off'
    return { mode, deviceId: typeof raw?.deviceId === 'string' ? raw.deviceId : '' }
  } catch {
    return DEFAULT_NARRATION
  }
}

export function saveNarration(s: NarrationSettings) {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(s))
}

const AUDIO_MIME = ['audio/mp4;codecs=mp4a.40.2', 'audio/webm;codecs=opus', 'audio/webm']

export type NarrationClip = { blob: Blob; ext: 'mp4' | 'webm'; startedAtMs: number }

export type NarrationSource = { settings: NarrationSettings; testFile?: () => Promise<ArrayBuffer> }

/** An open audio source (microphone or test file) with a level reading and a recorder. */
export class NarrationCapture {
  private recorder: MediaRecorder | null = null
  private chunks: Blob[] = []
  private startedAtMs = 0
  private data: Float32Array<ArrayBuffer>
  private playing: AudioBufferSourceNode | null = null

  private constructor(
    readonly stream: MediaStream,
    private ctx: AudioContext,
    private analyser: AnalyserNode,
    private tracks: MediaStreamTrack[],
    private buffer: AudioBuffer | null,
    private destination: MediaStreamAudioDestinationNode | null,
  ) {
    this.data = new Float32Array(analyser.fftSize)
  }

  static async open({ settings, testFile }: NarrationSource): Promise<NarrationCapture> {
    const ctx = new AudioContext()
    const analyser = ctx.createAnalyser()
    analyser.fftSize = 1024
    try {
      if (settings.mode === 'file') {
        if (!testFile) throw new Error('No narration test file is available.')
        const buffer = await ctx.decodeAudioData(await testFile())
        const destination = ctx.createMediaStreamDestination()
        return new NarrationCapture(destination.stream, ctx, analyser, [], buffer, destination)
      }
      if (!navigator.mediaDevices?.getUserMedia) throw new Error('This webview cannot use a microphone.')
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: settings.deviceId ? { deviceId: { exact: settings.deviceId } } : true,
      })
      ctx.createMediaStreamSource(stream).connect(analyser)
      return new NarrationCapture(stream, ctx, analyser, stream.getTracks(), null, null)
    } catch (err) {
      await ctx.close().catch(() => {})
      throw new Error(micErrorMessage(err))
    }
  }

  /** Current loudness, 0 to 1 (about -60 dB to 0 dB). */
  level(): number {
    this.analyser.getFloatTimeDomainData(this.data)
    let sum = 0
    for (const v of this.data) sum += v * v
    const db = 20 * Math.log10(Math.sqrt(sum / this.data.length) || 1e-6)
    return Math.min(1, Math.max(0, (db + 60) / 60))
  }

  /**
   * Starts capturing. With `record: false` only the test file starts playing, for callers whose own
   * recorder takes `stream`. Resolves once capture has started; `startedAtMs` is that moment.
   */
  async start({ record = true }: { record?: boolean } = {}): Promise<void> {
    await this.ctx.resume()
    if (this.buffer && this.destination) {
      const src = this.ctx.createBufferSource()
      src.buffer = this.buffer
      src.connect(this.destination)
      src.connect(this.analyser)
      this.playing = src
    }
    if (record) {
      const mimeType = AUDIO_MIME.find((m) => MediaRecorder.isTypeSupported(m))
      this.recorder = new MediaRecorder(this.stream, mimeType ? { mimeType } : undefined)
      this.recorder.ondataavailable = (e) => e.data.size && this.chunks.push(e.data)
      await new Promise<void>((resolve) => {
        this.recorder!.onstart = () => resolve()
        this.recorder!.start(1000)
      })
    }
    this.startedAtMs = Date.now()
    this.playing?.start()
  }

  stop(): Promise<NarrationClip> {
    const recorder = this.recorder
    if (!recorder) return Promise.reject(new Error('Narration was not recording.'))
    return new Promise((resolve) => {
      recorder.onstop = () => {
        const type = recorder.mimeType || 'audio/webm'
        resolve({ blob: new Blob(this.chunks, { type }), ext: type.includes('mp4') ? 'mp4' : 'webm', startedAtMs: this.startedAtMs })
      }
      if (recorder.state !== 'inactive') recorder.stop()
    })
  }

  close() {
    this.playing?.stop()
    this.tracks.forEach((t) => t.stop())
    void this.ctx.close().catch(() => {})
  }
}

export function micErrorMessage(err: unknown): string {
  if (err instanceof DOMException) {
    if (err.name === 'NotAllowedError' || err.name === 'SecurityError') {
      return 'Microphone access was denied. Allow it for this app in System Settings, Privacy & Security, Microphone, then try again.'
    }
    if (err.name === 'NotFoundError') return 'No microphone was found.'
    if (err.name === 'NotReadableError') return 'The microphone is in use by another app.'
    return err.message || err.name
  }
  return err instanceof Error ? err.message : String(err)
}

export async function listMicrophones(): Promise<MediaDeviceInfo[]> {
  if (!navigator.mediaDevices?.enumerateDevices) return []
  return (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'audioinput')
}
