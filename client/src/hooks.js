import { useCallback, useEffect, useRef, useState } from 'react'

// Calls `callback` now and then `delay` ms after each call settles (never overlapping).
// A null delay or active=false stops polling.
export function usePolling(callback, delay, active = true) {
  const saved = useRef(callback)
  useEffect(() => {
    saved.current = callback
  }, [callback])
  useEffect(() => {
    if (!active || delay == null) return undefined
    let cancelled = false
    let timer
    const tick = async () => {
      try {
        await saved.current()
      } catch {
        // callers report their own errors
      }
      if (!cancelled) timer = setTimeout(tick, delay)
    }
    tick()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [delay, active])
}

const TABS = ['tasks', 'scripts']
// Older links: #/runs/<id> is what nauto submit prints.
const ALIASES = { runs: 'tasks', run: 'tasks' }

function readHash() {
  const parts = window.location.hash
    .replace(/^#\/?/, '')
    .split('/')
    .filter(Boolean)
    .map((part) => {
      try {
        return decodeURIComponent(part)
      } catch {
        return part
      }
    })
  const named = ALIASES[parts[0]] ?? parts[0]
  const tab = TABS.includes(named) ? named : 'tasks'
  return { tab, id: parts.slice(1).join('/') || null }
}

// The current tab and item (e.g. #/tasks/<id>), kept in the URL so views can be
// bookmarked, reloaded and navigated with the back button.
export function useHashLocation() {
  const [location, setLocation] = useState(readHash)
  useEffect(() => {
    const update = () => setLocation(readHash())
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const navigate = useCallback((tab, id = null) => {
    const suffix = id ? `/${id.split('/').map(encodeURIComponent).join('/')}` : ''
    const hash = `#/${tab}${suffix}`
    if (window.location.hash !== hash) window.location.hash = hash
    setLocation({ tab, id })
  }, [])
  return [location, navigate]
}

// A clock that ticks every `interval` ms while `active` (for live durations).
export function useNow(active, interval = 1000) {
  const [now, setNow] = useState(() => Date.now() / 1000)
  useEffect(() => {
    if (!active) return undefined
    const timer = setInterval(() => setNow(Date.now() / 1000), interval)
    return () => clearInterval(timer)
  }, [active, interval])
  return now
}
