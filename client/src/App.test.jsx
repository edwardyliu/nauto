import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import App from './App.jsx'
import { CONFIG, job, json, mockApi, ok, task } from './testing.js'

const catalog = [
  { env: 'TEST', name: 'TEST LUT' },
  { env: 'TEST', name: 'TEST MOUSE' },
]

let tasks
let detail
let events
let workers

function routes(extra = {}) {
  return mockApi({
    'GET /api/keys': () => json(catalog),
    'GET /api/config': () => ok(CONFIG),
    'GET /api/tasks': () => ok(tasks()),
    'GET /api/workers': () => ok(workers()),
    'GET /api/tasks/*': (url) =>
      url.includes('/events') ? ok({ events: events(url), next: '9-0' }) : ok(detail()),
    'POST /api/job': (url, options) => {
      const body = JSON.parse(options.body)
      if (body.receipt !== undefined && !body.receipt.includes('@')) {
        return json({ status: 'error', message: 'invalid request: receipt' }, 400)
      }
      return ok({ job_id: 'abc123', task_id: 'abc123' }, 202)
    },
    ...extra,
  })
}

beforeEach(() => {
  window.history.replaceState(null, '', '/')
  tasks = () => []
  detail = () => ({ ...task(), jobs: [job()] })
  events = () => []
  workers = () => []
  routes()
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

async function addRow(user) {
  fireEvent.click(screen.getByLabelText('add rows'))
  const dialog = await screen.findByRole('dialog')
  fireEvent.change(within(dialog).getByLabelText('User ID'), { target: { value: user } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Add' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
}

test('loads the catalog and queues a job with the table rows', async () => {
  render(<App />)
  await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/keys', expect.anything()))
  await addRow('ann')
  expect(screen.getByDisplayValue('ann')).toBeTruthy()

  fireEvent.change(screen.getByLabelText('Email report to'), { target: { value: 'ops@example.com' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))

  expect(await screen.findByTestId('task-id')).toHaveProperty('textContent', 'abc123')
  const [, options] = fetch.mock.calls.find(([url]) => url === '/api/job')
  const body = JSON.parse(options.body)
  expect(body).toEqual({
    receipt: 'ops@example.com',
    data: [{ usrId: 'ann', orderId: '', lut: '', env: '', name: '' }],
  })
  expect(options.headers['Content-Type']).toBe('application/json')
  // ...and opens the new task to watch it.
  expect(await screen.findByText('demo')).toBeTruthy()
  expect(window.location.hash).toBe('#/tasks/abc123')
})

test('the report email is optional', async () => {
  render(<App />)
  await addRow('ann')
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(await screen.findByTestId('task-id')).toBeTruthy()
  const [, options] = fetch.mock.calls.find(([url]) => url === '/api/job')
  expect(JSON.parse(options.body)).not.toHaveProperty('receipt')
})

test('shows the server error message', async () => {
  render(<App />)
  await addRow('bob')
  fireEvent.change(screen.getByLabelText('Email report to'), { target: { value: 'nope' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(await screen.findByText('invalid request: receipt')).toBeTruthy()
})

test('filters and deletes selected rows', async () => {
  render(<App />)
  await addRow('ann')
  await addRow('bob')
  fireEvent.change(screen.getByLabelText('search rows'), { target: { value: 'bo' } })
  expect(screen.queryByDisplayValue('ann')).toBeNull()
  fireEvent.click(screen.getByLabelText('select row bob'))
  fireEvent.click(screen.getByLabelText('delete selected rows'))
  fireEvent.change(screen.getByLabelText('search rows'), { target: { value: '' } })
  expect(screen.getByDisplayValue('ann')).toBeTruthy()
  expect(screen.queryByDisplayValue('bob')).toBeNull()
})

test('lists tasks and shows a task with its jobs, live view and logs', async () => {
  tasks = () => [task({ jobs_done: 0 }), task({ id: 'old1', title: 'yesterday', status: 'failed', jobs_failed: 1 })]
  events = () => [
    { id: '1-0', kind: 'job_started', job_id: 'job1', job: 'hello[1]', ts: 1_700_000_001, attempt: 1 },
    {
      id: '2-0',
      kind: 'step_finished',
      job_id: 'job1',
      job: 'hello[1]',
      ts: 1_700_000_002,
      workflow: 'hello',
      step: 0,
      action: 'goto',
      label: null,
      status: 'passed',
      duration_ms: 120,
      attempts: 1,
      error: null,
    },
    { id: '3-0', kind: 'log', job_id: 'job1', job: 'hello[1]', ts: 1_700_000_003, level: 'warning', message: 'hello ann' },
    { id: '4-0', kind: 'log', job_id: '', job: '', ts: 1_700_000_004, level: 'info', message: 'task started: 1 job(s)', source: 'worker' },
  ]
  render(<App />)
  fireEvent.click(screen.getByRole('link', { name: /Tasks/ }))
  const row = await screen.findByTestId('task-abc123')
  expect(within(row).getByText('Running')).toBeTruthy()
  expect(within(screen.getByTestId('task-old1')).getByText('Failed')).toBeTruthy()

  const summary = screen.getByRole('region', { name: 'task summary' })
  expect(within(summary).getAllByText('of the latest 2 tasks')).toHaveLength(2) // passed and failed
  expect(within(summary).getByText('right now').previousSibling.textContent).toBe('1')

  fireEvent.click(row)
  expect(await screen.findByText('Live view · hello[1]')).toBeTruthy()
  const image = await screen.findByAltText('live view of hello[1]')
  expect(image.getAttribute('src')).toMatch(/^\/api\/tasks\/abc123\/frames\/job1\?v=\d+$/)
  expect(screen.getByText(/step 2: click — submit/)).toBeTruthy()

  const log = await screen.findByRole('log', { name: 'task log' })
  await waitFor(() => expect(within(log).getByText(/hello ann/)).toBeTruthy())
  expect(within(log).getByText(/step 1 goto · 120 ms/)).toBeTruthy()
  expect(within(log).getByText(/task started: 1 job/)).toBeTruthy()
  // The test API repeats the same events on every poll: they are shown once.
  await new Promise((resolve) => setTimeout(resolve, 1300))
  expect(within(log).getAllByText(/hello ann/)).toHaveLength(1)

  fireEvent.mouseDown(screen.getByLabelText('Level'))
  fireEvent.click(await screen.findByRole('option', { name: 'warning and up' }))
  await waitFor(() => expect(within(log).queryByText(/step 1 goto/)).toBeNull())
  expect(within(log).getByText(/hello ann/)).toBeTruthy()
})

test('announces tasks that finish while the page is open', async () => {
  let calls = 0
  tasks = () => {
    calls += 1
    return [task({ status: calls === 1 ? 'running' : 'passed', jobs_done: 1, jobs_passed: 1 })]
  }
  render(<App />)
  expect(await screen.findByText(/Task "demo" passed \(1 passed, 0 failed\)/, {}, { timeout: 5000 })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'View' }))
  await waitFor(() => expect(window.location.hash).toBe('#/tasks/abc123'))
}, 10_000)

test('shows results and errors of finished tasks', async () => {
  window.history.replaceState(null, '', '/#/tasks/abc123')
  detail = () => ({
    ...task({ status: 'failed', finished: 1_700_000_009, jobs_done: 1, jobs_failed: 1 }),
    jobs: [job({ status: 'failed', step: null, error: 'click failed', finished: 1_700_000_009 })],
    result: {
      passed: 0,
      failed: 1,
      emailed: false,
      rows: [{ usrId: 'hello[1]', env: 'CUSTOM', name: 'hello', status: 'failed', orderId: '', memos: '', error: 'click failed' }],
    },
  })
  render(<App />)
  const results = await screen.findByRole('table', { name: 'results' })
  expect(within(results).getAllByText('click failed')).toHaveLength(1)
  expect(within(results).getByText('Last output')).toBeTruthy()
  expect(screen.getByText(/Results · 0 passed, 1 failed/)).toBeTruthy()
})

test('shows which worker runs which task, and warns when none is up', async () => {
  tasks = () => [task()]
  render(<App />)
  fireEvent.click(screen.getByRole('link', { name: /Tasks/ }))
  expect(await screen.findByText(/No workers are running/)).toBeTruthy()
  cleanup()

  workers = () => [
    { name: 'w1', hostname: 'box', pid: 7, state: 'busy', task_id: 'abc123', birth: 1, heartbeat: 2 },
    { name: 'w2', hostname: 'box', pid: 8, state: 'idle', task_id: null, birth: 1, heartbeat: 2 },
  ]
  render(<App />)
  const bar = await screen.findByRole('region', { name: 'workers' })
  expect(within(bar).getByText('box:8 · idle')).toBeTruthy()
  fireEvent.click(await within(bar).findByText('box:7 · running demo'))
  await waitFor(() => expect(window.location.hash).toBe('#/tasks/abc123'))
})

test('reports unknown tasks', async () => {
  window.history.replaceState(null, '', '/#/tasks/gone')
  routes({ 'GET /api/tasks/*': () => json({ status: 'error', message: 'unknown task' }, 404) })
  render(<App />)
  expect(await screen.findByText('This task does not exist or has expired.')).toBeTruthy()
})

test('switches between light, dark and system colour modes', async () => {
  window.localStorage.removeItem('nauto-mode')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'dark mode' }))
  await waitFor(() => expect(window.localStorage.getItem('nauto-mode')).toBe('dark'))
  expect(screen.getByRole('button', { name: 'dark mode' }).getAttribute('aria-pressed')).toBe('true')
  fireEvent.click(screen.getByRole('button', { name: 'system mode' }))
  await waitFor(() => expect(window.localStorage.getItem('nauto-mode')).toBe('system'))
})

test('navigates with the sidebar links', async () => {
  render(<App />)
  const scripts = screen.getByRole('link', { name: 'Scripts' })
  expect(scripts.getAttribute('href')).toBe('#/scripts')
  fireEvent.click(scripts)
  await waitFor(() => expect(window.location.hash).toBe('#/scripts'))
  expect(screen.getByRole('link', { name: 'Scripts' }).getAttribute('aria-current')).toBe('page')
  expect(await screen.findByRole('heading', { name: 'Scripts' })).toBeTruthy()
})

test('asks for the access token when the service requires one', async () => {
  let signedIn = false
  routes({
    'GET /api/session': () => ok({ required: true, authenticated: signedIn }),
    'POST /api/session': (url, options) => {
      if (JSON.parse(options.body).token !== 'right-token-1234567') {
        return json({ status: 'error', message: 'that is not the access token', auth: 'required' }, 401)
      }
      signedIn = true
      return ok({ required: true, authenticated: true })
    },
  })
  render(<App />)
  const form = await screen.findByRole('form', { name: 'sign in' })
  fireEvent.change(within(form).getByLabelText(/Access token/), { target: { value: 'wrong' } })
  fireEvent.click(within(form).getByRole('button', { name: 'Sign in' }))
  expect(await within(form).findByText('that is not the access token')).toBeTruthy()
  fireEvent.change(within(form).getByLabelText(/Access token/), { target: { value: 'right-token-1234567' } })
  fireEvent.click(within(form).getByRole('button', { name: 'Sign in' }))
  await waitFor(() => expect(screen.queryByRole('form', { name: 'sign in' })).toBeNull())
  expect(screen.getByRole('link', { name: 'Scripts' })).toBeTruthy()
})

test('a 401 from any call shows the sign-in screen', async () => {
  routes({ 'GET /api/tasks': () => json({ status: 'error', message: 'sign in', auth: 'required' }, 401) })
  render(<App />)
  expect(await screen.findByRole('form', { name: 'sign in' })).toBeTruthy()
})

test('shows what Python tasks returned', async () => {
  window.history.replaceState(null, '', '/#/tasks/abc123')
  detail = () => ({
    ...task({ status: 'passed', finished: 1_700_000_009, jobs_done: 1, jobs_passed: 1 }),
    jobs: [job({ status: 'passed', step: null, steps_total: null, steps_done: 3, finished: 1_700_000_009 })],
    result: {
      kind: 'python',
      passed: 1,
      failed: 0,
      emailed: false,
      rows: [{ usrId: 'buy[1]', env: '', name: 'buy', status: 'passed', orderId: '', memos: '', error: '', value: { sku: 'A1', qty: 2 } }],
    },
  })
  render(<App />)
  const results = await screen.findByRole('table', { name: 'results' })
  expect(within(results).getByText('Returned')).toBeTruthy()
  expect(within(results).getByText('{"sku":"A1","qty":2}')).toBeTruthy()
  expect(within(results).getByText('Task')).toBeTruthy()
  expect(screen.getByText(/3 steps/)).toBeTruthy()
})
