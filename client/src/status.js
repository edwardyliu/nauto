// Task / job status presentation and time formatting.

export const STATUS = {
  queued: { label: 'Queued', color: 'default' },
  running: { label: 'Running', color: 'info' },
  passed: { label: 'Passed', color: 'success' },
  failed: { label: 'Failed', color: 'error' },
  error: { label: 'Error', color: 'warning' },
  skipped: { label: 'Skipped', color: 'default' },
  ignored: { label: 'Ignored', color: 'default' },
}

export const isActive = (status) => status === 'queued' || status === 'running'

export function formatClock(ts) {
  if (!ts) return '—'
  return new Date(ts * 1000).toLocaleTimeString([], { hour12: false })
}

export function formatDateTime(ts) {
  if (!ts) return '—'
  return new Date(ts * 1000).toLocaleString([], { hour12: false })
}

export function formatDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return '—'
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`
  if (seconds < 60) return `${seconds.toFixed(1)} s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} min ${Math.round(seconds % 60)} s`
}

// Elapsed time of a task or job: until it finished, or until now while it runs.
export function elapsed(item, now = Date.now() / 1000) {
  const start = item.started ?? null
  if (start == null) return null
  const end = item.finished ?? (isActive(item.status) ? now : null)
  return end == null ? null : Math.max(0, end - start)
}

export function formatBytes(size) {
  if (size == null) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} kB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}
