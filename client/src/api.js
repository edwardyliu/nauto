// Thin wrappers around the nauto service API. Errors carry the server's message.

async function readJson(response) {
  try {
    return await response.json()
  } catch {
    return {}
  }
}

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
  const response = await fetch(`/api/${kind}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ receipt, data }),
  })
  const body = await readJson(response)
  if (!response.ok) {
    throw new Error(body.message || `request failed (${response.status})`)
  }
  return body.data.job_id
}
