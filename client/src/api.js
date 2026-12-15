// Thin wrappers around the nauto service API. Errors carry the server's message
// (and, for script problems, `details.line` / `details.column`). A 401 means the
// service wants its access token: listeners registered with onAuthRequired() hear
// about it, so the app can show the sign-in screen.

const authListeners = new Set()

export function onAuthRequired(listener) {
  authListeners.add(listener)
  return () => authListeners.delete(listener)
}

async function readJson(response) {
  try {
    return await response.json()
  } catch {
    return {}
  }
}

async function request(url, { method = 'GET', body } = {}) {
  const options = { method, headers: { Accept: 'application/json' } }
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }
  const response = await fetch(url, options)
  const payload = await readJson(response)
  if (response.status === 401 && url !== '/api/session') {
    authListeners.forEach((listener) => listener())
  }
  if (!response.ok) {
    const error = new Error(payload.message || `request failed (${response.status})`)
    error.status = response.status
    error.details = payload
    throw error
  }
  return payload
}

const path = (id) => id.split('/').map(encodeURIComponent).join('/')

export const fetchSession = () => request('/api/session').then((body) => body.data)

export const signIn = (token) =>
  request('/api/session', { method: 'POST', body: { token } }).then((body) => body.data)

export const signOut = () => request('/api/session', { method: 'DELETE' })

export const fetchConfig = () => request('/api/config').then((body) => body.data)

// Runs (the UI calls them tasks internally: one run, many jobs).
export const fetchTasks = (limit = 50) => request(`/api/runs?limit=${limit}`).then((body) => body.data)

export const fetchTask = (id) => request(`/api/runs/${encodeURIComponent(id)}`).then((body) => body.data)

export const fetchEvents = (id, after = '0') =>
  request(`/api/runs/${encodeURIComponent(id)}/events?after=${encodeURIComponent(after)}`).then((body) => ({
    events: body.data.events,
    next: body.data.cursor,
  }))

export const cancelTask = (id) =>
  request(`/api/runs/${encodeURIComponent(id)}/cancel`, { method: 'POST', body: {} }).then((body) => body.data)

export const fetchWorkers = () => request('/api/workers').then((body) => body.data)

export const frameUrl = (taskId, jobId, version) =>
  `/api/runs/${encodeURIComponent(taskId)}/frames/${encodeURIComponent(jobId)}?v=${version}`

export const fetchScripts = () => request('/api/scripts').then((body) => body.data)

export const fetchScript = (id) => request(`/api/scripts/${path(id)}`).then((body) => body.data)

export const validateScript = (script) =>
  request('/api/scripts/validate', { method: 'POST', body: script }).then((body) => body.data)

export const saveScript = (id, script) =>
  request(`/api/scripts/${encodeURIComponent(id)}`, { method: 'PUT', body: script }).then(
    (body) => body.data,
  )

export const deleteScript = (id) =>
  request(`/api/scripts/${encodeURIComponent(id)}`, { method: 'DELETE' })

// "k=v" lines (or an object) as an object.
export function parseVariables(value) {
  if (value && typeof value === 'object') return value
  const result = {}
  for (const line of String(value ?? '').split(/\r?\n|;/)) {
    const text = line.trim()
    if (!text) continue
    const at = text.indexOf('=')
    if (at <= 0) throw new Error(`"${text}" is not name=value`)
    result[text.slice(0, at).trim()] = text.slice(at + 1).trim()
  }
  return result
}

// Queue a run (POST /api/runs) and return its id. `run` is one of:
//   { python: true, source, name } or { python: true, scriptId }   with `task`
//   { format, source }  or  { scriptId, workflow }                 (workflows)
// plus `inputs` (object or "k=v" lines), `rows` and `browsers`.
export async function runDirect(run) {
  const body = {}
  if (run.python) {
    body.script = run.scriptId ? { id: run.scriptId } : { source: run.source, filename: `${(run.name || 'script').replace(/-/g, '_')}.py` }
    if (run.task) body.task = run.task
  } else if (run.scriptId) {
    body.workflows = { id: run.scriptId, ...(run.workflow ? { only: [run.workflow] } : {}) }
  } else {
    body.workflows = { source: run.source, format: run.format }
  }
  const inputs = parseVariables(run.inputs)
  if (Object.keys(inputs).length > 0) body.inputs = inputs
  if (run.rows?.length) body.rows = run.rows
  if (run.browsers?.length) body.browsers = run.browsers
  const response = await request('/api/runs', { method: 'POST', body })
  return response.data.run_id
}

// { python: { classes, functions, errors }, workflows: { actions, aliases } }
export const fetchReference = () => request('/api/reference').then((body) => body.data)
