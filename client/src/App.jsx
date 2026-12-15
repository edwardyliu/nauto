import { useCallback, useEffect, useRef, useState } from 'react'

import {
  fetchCatalog,
  fetchConfig,
  fetchSession,
  fetchTasks,
  fetchWorkers,
  onAuthRequired,
  signOut,
  submitTask,
} from './api.js'
import { useHashLocation, usePolling } from './hooks.js'
import { isActive, STATUS } from './status.js'
import { AppTheme } from './theme.jsx'
import AppShell from './components/AppShell.jsx'
import Notification from './components/Notification.jsx'
import OrdersTable from './components/OrdersTable.jsx'
import ScriptsView from './components/ScriptsView.jsx'
import SignIn from './components/SignIn.jsx'
import TasksView from './components/TasksView.jsx'

const DEFAULT_CONFIG = { editable: false, email: true, formats: ['python'], max_rows: 500, auth: false }
const SEVERITY = { passed: 'success', failed: 'error', error: 'warning' }
const OUTCOME = { passed: 'passed', failed: 'failed', error: 'stopped with an error' }
// The browser's Notification API (not the snackbar component imported above).
const canNotify = () => typeof globalThis.Notification === 'function'

export default function App() {
  return (
    <AppTheme>
      <Workspace />
    </AppTheme>
  )
}

// Asks for the access token when the service requires one: when the session check
// says so, or whenever the API answers 401 (e.g. after the token was rotated).
function Workspace() {
  const [access, setAccess] = useState('open')

  useEffect(() => {
    let cancelled = false
    fetchSession()
      .then((state) => {
        if (!cancelled && state.required && !state.authenticated) setAccess('sign-in')
      })
      .catch(() => {}) // a 401 is handled below; older services have no sessions
    const stop = onAuthRequired(() => setAccess('sign-in'))
    return () => {
      cancelled = true
      stop()
    }
  }, [])

  if (access === 'sign-in') return <SignIn onSignedIn={() => setAccess('open')} />
  return (
    <Console
      onSignOut={async () => {
        await signOut().catch(() => {})
        setAccess('sign-in')
      }}
    />
  )
}

function Console({ onSignOut }) {
  const [location, navigate] = useHashLocation()
  const [config, setConfig] = useState(DEFAULT_CONFIG)
  const [catalog, setCatalog] = useState([])
  const [rows, setRows] = useState([])
  const [receipt, setReceipt] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const [tasks, setTasks] = useState([])
  const [tasksLoaded, setTasksLoaded] = useState(false)
  const [workers, setWorkers] = useState(null)
  const [desktop, setDesktop] = useState(
    () => canNotify() && globalThis.Notification.permission === 'granted',
  )
  const seen = useRef(new Map())

  const loadCatalog = useCallback(() => {
    fetchCatalog()
      .then(setCatalog)
      .catch((error) => setNotice({ severity: 'error', message: error.message }))
  }, [])

  useEffect(() => {
    loadCatalog()
    fetchConfig()
      .then(setConfig)
      .catch(() => setConfig(DEFAULT_CONFIG))
  }, [loadCatalog])

  const announce = useCallback(
    (task) => {
      const outcome = OUTCOME[task.status] ?? STATUS[task.status]?.label.toLowerCase() ?? task.status
      const message = `Task ${task.title ? `"${task.title}"` : task.id} ${outcome}`
      setNotice({
        severity: SEVERITY[task.status] ?? 'info',
        message: `${message} (${task.jobs_passed} passed, ${task.jobs_failed} failed)`,
        action: { label: 'View', onClick: () => navigate('tasks', task.id) },
      })
      if (desktop && canNotify() && document.visibilityState !== 'visible') {
        try {
          new globalThis.Notification('nauto', { body: message, tag: task.id })
        } catch {
          // some browsers only allow notifications from a service worker
        }
      }
    },
    [desktop, navigate],
  )

  const loadTasks = useCallback(async () => {
    const latest = await fetchTasks()
    for (const task of latest) {
      const before = seen.current.get(task.id)
      if (before && isActive(before) && !isActive(task.status)) announce(task)
      seen.current.set(task.id, task.status)
    }
    setTasks(latest)
    setTasksLoaded(true)
  }, [announce])

  const active = tasks.filter((task) => isActive(task.status)).length
  usePolling(loadTasks, active > 0 || location.tab === 'tasks' ? 2000 : 10000)

  const loadWorkers = useCallback(async () => {
    try {
      setWorkers(await fetchWorkers())
    } catch {
      setWorkers(null) // the task list reports API problems
    }
  }, [])
  usePolling(loadWorkers, location.tab === 'tasks' ? 5000 : 15000)

  useEffect(() => {
    document.title = active > 0 ? `(${active}) nauto` : 'nauto'
  }, [active])

  const queued = useCallback(
    (taskId) => {
      seen.current.set(taskId, 'queued')
      setNotice({ severity: 'success', message: 'Task queued.', taskId })
      navigate('tasks', taskId)
      loadTasks().catch(() => {})
    },
    [navigate, loadTasks],
  )

  const submit = async (kind) => {
    setBusy(true)
    setNotice({ severity: 'info', message: 'Submitting your request...' })
    try {
      queued(await submitTask(kind, receipt, rows))
    } catch (error) {
      setNotice({ severity: 'error', message: error.message })
    } finally {
      setBusy(false)
    }
  }

  const toggleDesktop = async () => {
    if (desktop) {
      setDesktop(false)
      return
    }
    if (!canNotify()) {
      setNotice({ severity: 'warning', message: 'This browser cannot show notifications.' })
      return
    }
    const permission = await globalThis.Notification.requestPermission()
    setDesktop(permission === 'granted')
    if (permission !== 'granted') {
      setNotice({ severity: 'warning', message: 'Notifications are blocked for this site.' })
    }
  }

  const onNotice = useCallback((value) => setNotice(value), [])

  return (
    <>
      <AppShell
        tab={location.tab}
        onNavigate={(tab) => navigate(tab)}
        activeCount={active}
        workers={workers}
        desktop={desktop}
        onToggleDesktop={toggleDesktop}
        onSignOut={config.auth ? onSignOut : undefined}
      >
        {location.tab === 'run' && (
          <OrdersTable
            busy={busy}
            catalog={catalog}
            email={config.email}
            onScan={() => submit('scan')}
            onSend={() => submit('job')}
            onError={(message) => setNotice({ severity: 'error', message })}
            receipt={receipt}
            rows={rows}
            setReceipt={setReceipt}
            setRows={setRows}
          />
        )}
        {location.tab === 'tasks' && (
          <TasksView
            tasks={tasks}
            loaded={tasksLoaded}
            onRefresh={() => loadTasks().catch((error) => onNotice({ severity: 'error', message: error.message }))}
            selectedId={location.id}
            onSelect={(id) => navigate('tasks', id)}
            onBack={() => navigate('tasks')}
            onNotice={onNotice}
            workers={workers}
          />
        )}
        {location.tab === 'scripts' && (
          <ScriptsView
            config={config}
            selectedId={location.id}
            onSelect={(id) => navigate('scripts', id)}
            onQueued={queued}
            onNotice={onNotice}
            onCatalogChanged={loadCatalog}
          />
        )}
      </AppShell>
      <Notification notice={notice} onClose={() => setNotice(null)} />
    </>
  )
}
