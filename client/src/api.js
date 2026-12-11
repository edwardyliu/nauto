// Thin wrappers around the nauto service API. Errors carry the server's message
// (and, for script problems, `details.line` / `details.column`).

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
  if (!response.ok) {
    const error = new Error(payload.message || `request failed (${response.status})`)
    error.status = response.status
    error.details = payload
    throw error
  }
  return payload
}

const path = (id) => id.split('/').map(encodeURIComponent).join('/')

export async function fetchCatalog() {
  const response = await fetch('/api/keys', { headers: { Accept: 'application/json' } })
  if (!response.ok) {
    throw new Error(`could not load the catalog (${response.status})`)
  }
  return response.json()
}

// kind is "job" (run catalog workflows per user) or "scan" (find/look up orders).
export async function submitTask(kind, receipt, rows) {
  const data = rows.map(({ id: _id, ...row }) => row)
  const body = await request(`/api/${kind}`, {
    method: 'POST',
    body: receipt ? { receipt, data } : { data },
  })
  return body.data.job_id
}

export const fetchConfig = () => request('/api/config').then((body) => body.data)

export const fetchTasks = (limit = 50) => request(`/api/tasks?limit=${limit}`).then((body) => body.data)

export const fetchTask = (id) => request(`/api/tasks/${encodeURIComponent(id)}`).then((body) => body.data)

export const fetchEvents = (id, after = '0') =>
  request(`/api/tasks/${encodeURIComponent(id)}/events?after=${encodeURIComponent(after)}`).then(
    (body) => body.data,
  )

export const fetchWorkers = () => request('/api/workers').then((body) => body.data)

export const frameUrl = (taskId, jobId, version) =>
  `/api/tasks/${encodeURIComponent(taskId)}/frames/${encodeURIComponent(jobId)}?v=${version}`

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

// body: { workflow: {env, name} } or { script: {source, format, name} }, plus optional
// variables ("k=v" lines), rows (objects: one job each) and receipt.
export const runDirect = (body) =>
  request('/api/run', { method: 'POST', body }).then((response) => response.data.task_id)

export const fetchReference = () => request('/api/actions').then((body) => body.data)
