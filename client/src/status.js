// Run / job status presentation and time formatting.

export const STATUS = {
  queued: { label: 'Queued', color: 'default' },
  running: { label: 'Running', color: 'info' },
  passed: { label: 'Passed', color: 'success' },
  failed: { label: 'Failed', color: 'error' },
  error: { label: 'Error', color: 'warning' },
  cancelled: { label: 'Cancelled', color: 'default' },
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

// "just now", "4 min ago", "3 h ago", then the date.
export function formatRelative(ts, now = Date.now() / 1000) {
  if (!ts) return '—'
  const seconds = Math.max(0, now - ts)
  if (seconds < 45) return 'just now'
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`
  return new Date(ts * 1000).toLocaleDateString([], { month: 'short', day: 'numeric' })
}

export function formatBytes(size) {
  if (size == null) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} kB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}
