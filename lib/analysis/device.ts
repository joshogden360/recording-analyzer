import type { Device, VideoMeta } from './types'

// Heuristic on aspect ratio of the recording. Portrait phones ~0.46, tablets ~0.75,
// desktop 16:9 / 16:10 ~0.56-0.63 landscape.
export function detectDevice({ width, height }: Pick<VideoMeta, 'width' | 'height'>): Device {
  if (!width || !height) return 'desktop'
  const ratio = Math.min(width, height) / Math.max(width, height)
  const portrait = height > width
  if (portrait) return ratio < 0.62 ? 'mobile' : 'tablet'
  if (ratio < 0.5) return 'mobile'
  if (ratio >= 0.7) return 'tablet'
  return 'desktop'
}

export function readVideoMeta(url: string): Promise<VideoMeta> {
  return new Promise((resolve, reject) => {
    const video = document.createElement('video')
    video.preload = 'metadata'
    video.muted = true
    const done = () =>
      resolve({
        width: video.videoWidth,
        height: video.videoHeight,
        duration: Number.isFinite(video.duration) ? video.duration : 0,
      })
    video.onloadedmetadata = () => {
      if (Number.isFinite(video.duration)) return done()
      // MediaRecorder WebM has no duration header; seeking past the end makes the browser compute it.
      video.ondurationchange = () => {
        if (!Number.isFinite(video.duration)) return
        video.ondurationchange = null
        done()
      }
      video.currentTime = Number.MAX_SAFE_INTEGER
    }
    video.onerror = () => reject(new Error('Unreadable video'))
    video.src = url
  })
}
