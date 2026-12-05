export function formatTime(seconds: number, precise = true) {
  if (!Number.isFinite(seconds)) return '--:--'
  const m = Math.floor(seconds / 60)
  const s = seconds - m * 60
  const ss = precise ? s.toFixed(1).padStart(4, '0') : Math.floor(s).toString().padStart(2, '0')
  return `${m.toString().padStart(2, '0')}:${ss}`
}

export function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i++
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[i]}`
}
