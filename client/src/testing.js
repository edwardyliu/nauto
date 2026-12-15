// Test helpers: a tiny router for the mocked fetch.
import { vi } from 'vitest'

export const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

// routes: { 'GET /api/config': (url, options) => Response, 'GET /api/runs/*': ... }
export function mockApi(routes) {
  const fetch = vi.fn(async (url, options = {}) => {
    const method = options.method ?? 'GET'
    const path = url.split('?')[0]
    for (const [key, handler] of Object.entries(routes)) {
      const [verb, pattern] = key.split(' ')
      const matches = pattern.endsWith('*') ? path.startsWith(pattern.slice(0, -1)) : path === pattern
      if (verb === method && matches) return handler(url, options)
    }
    return json({ status: 'error', message: `no route for ${method} ${path}` }, 404)
  })
  globalThis.fetch = fetch
  return fetch
}

export const ok = (data, status = 200) => json({ status: 'success', data }, status)

export const CONFIG = {
  editable: true,
  formats: ['python', 'json', 'xml', 'csv', 'tsv'],
  max_rows: 1000,
  auth: false,
  default_browser: 'chromium',
  artifacts: false,
}

export function task(overrides = {}) {
  return {
    id: 'abc123',
    kind: 'python',
    title: 'demo',
    status: 'running',
    created: 1_700_000_000,
    started: 1_700_000_001,
    finished: null,
    jobs_total: 1,
    jobs_done: 0,
    jobs_passed: 0,
    jobs_failed: 0,
    jobs_skipped: 0,
    browsers: ['chromium'],
    error: null,
    result: null,
    ...overrides,
  }
}

export function job(overrides = {}) {
  return {
    id: 'job1',
    name: 'hello[1]',
    order: 0,
    status: 'running',
    workflows: ['hello'],
    steps_total: 2,
    steps_done: 1,
    step: { workflow: 'hello', index: 1, action: 'click', label: 'submit' },
    attempt: 1,
    started: 1_700_000_001,
    finished: null,
    error: null,
    frame: true,
    browser: 'chromium',
    ...overrides,
  }
}
