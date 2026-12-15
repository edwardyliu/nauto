import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import App from './App.jsx'
import { TEMPLATES } from './components/ScriptsView.jsx'
import { CONFIG, json, mockApi, ok, task } from './testing.js'

const HELLO_TASK = {
  name: 'hello',
  function: 'hello',
  line: 4,
  description: 'Say hello.',
  params: [{ name: 'who', annotation: 'str', default: "'world'", required: false }],
  accepts_any: false,
  is_async: false,
  retries: 0,
  timeout: null,
}
const CHECK_TASK = { ...HELLO_TASK, name: 'check', function: 'check', description: null, params: [] }
const SCRIPTS = [
  {
    id: 'hello',
    format: 'python',
    editable: true,
    modified: 1,
    error: null,
    description: 'Greetings.',
    tasks: [HELLO_TASK],
    workflows: [],
  },
  {
    id: 'test_lut',
    format: 'json',
    editable: false,
    modified: 1,
    error: null,
    description: null,
    tasks: [],
    workflows: [
      { env: null, name: 'TEST LUT', description: null, steps: 4 },
      { env: null, name: 'TEST MOUSE', description: null, steps: 2 },
    ],
  },
  {
    id: 'check',
    format: 'python',
    editable: false,
    modified: 1,
    error: null,
    description: null,
    tasks: [CHECK_TASK],
    workflows: [],
  },
]
const HELLO = 'import nauto\n\n\n@nauto.task\ndef hello(page, who: str = "world"):\n    nauto.log(f"hello {who}")\n'
const REFERENCE = {
  python: {
    classes: [
      {
        name: 'Page',
        access: 'page',
        doc: 'A browser tab.',
        members: [
          {
            name: 'click',
            kind: 'method',
            signature: "(selector: str, *, timeout: float | None = None) -> None",
            snippet: '"selector"',
            doc: 'Click the first element matching selector.',
          },
          {
            name: 'fill',
            kind: 'method',
            signature: '(selector: str, value: str) -> None',
            snippet: '"selector", "value"',
            doc: 'Replace the value of ``selector`` (see :meth:`Page.type`).',
          },
          { name: 'url', kind: 'property', signature: ' -> str', snippet: '', doc: 'The current URL.' },
        ],
      },
    ],
    functions: [{ name: 'nauto.log', signature: '(message: object) -> None', snippet: '"message"', doc: 'Log.' }],
    errors: [{ name: 'nauto.TimeoutError', doc: 'A browser action timed out.' }],
  },
  workflows: {
    actions: [
      {
        name: 'click',
        summary: 'Click an element.',
        description: 'Click an element.',
        positional: ['selector'],
        fields: [{ name: 'selector', required: false, default: null, description: 'Element.', templated: true }],
      },
    ],
    aliases: [{ name: 'warn', target: 'log', preset: { level: 'warning' } }],
  },
}

let config
let validate

function routes() {
  return mockApi({
    'GET /api/session': () => ok({ required: false, authenticated: true }),
    'GET /api/config': () => ok(config),
    'GET /api/runs': () => ok([]),
    'GET /api/runs/*': (url) =>
      url.includes('/events') ? ok({ events: [], cursor: '0' }) : ok({ ...task(), jobs: [] }),
    'GET /api/scripts': () => ok(SCRIPTS),
    'GET /api/scripts/hello': () => ok({ ...SCRIPTS[0], source: HELLO }),
    'GET /api/scripts/test_lut': () => ok({ ...SCRIPTS[1], source: '{"name": "TEST LUT"}' }),
    'GET /api/scripts/check': () => ok({ ...SCRIPTS[2], source: '# check\n' }),
    'POST /api/scripts/validate': (url, options) => validate(JSON.parse(options.body)),
    'PUT /api/scripts/*': (url, options) => {
      const body = JSON.parse(options.body)
      const id = decodeURIComponent(url.split('/').pop())
      return ok({ id, format: body.format, editable: true, modified: 2, error: null, tasks: [], workflows: [] }, 201)
    },
    'DELETE /api/scripts/*': () => ok({ id: 'hello' }),
    'POST /api/runs': () => ok({ run_id: 'abc123', jobs: 2, browsers: ['chromium'] }, 202),
    'GET /api/reference': () => ok(REFERENCE),
  })
}

beforeEach(() => {
  config = CONFIG
  validate = (body) =>
    body.format === 'python'
      ? ok({ workflows: [], tasks: [HELLO_TASK], description: null })
      : ok({ workflows: [{ env: 'TEST', name: 'TEST LUT', description: null, steps: 4 }], tasks: [] })
  window.history.replaceState(null, '', '/#/scripts')
  window.confirm = vi.fn(() => true) // happy-dom has no dialogs
  routes()
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const editor = () => screen.getByLabelText('script source')
const bodyOf = (method, path) => {
  const call = fetch.mock.calls.find(([url, options]) => url.startsWith(path) && options?.method === method)
  return call && JSON.parse(call[1].body)
}

test('creates, checks and saves a new Python script', async () => {
  render(<App />)
  expect(await screen.findByText('My scripts')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'New script' }))
  await waitFor(() => expect(editor().value).toBe(TEMPLATES.python))
  expect(TEMPLATES.python).toContain('@nauto.task')
  expect(await screen.findByText("1 task: hello(who='world')")).toBeTruthy()

  fireEvent.change(screen.getByLabelText('Script name'), { target: { value: 'my-check' } })
  fireEvent.change(editor(), { target: { value: HELLO } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(bodyOf('PUT', '/api/scripts/my-check')).toEqual({ format: 'python', source: HELLO }))
  expect(await screen.findByText('Saved my-check.')).toBeTruthy()
  await waitFor(() => expect(window.location.hash).toBe('#/scripts/my-check'))
})

test('shows syntax errors with their line', async () => {
  validate = () => json({ status: 'error', message: 'script.py:2:1: invalid syntax', line: 2, column: 1 }, 400)
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'New script' }))
  expect(await screen.findByText(/invalid syntax/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Go to line 2' })).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Run' }).disabled).toBe(true)
})

test('a script without tasks cannot run', async () => {
  validate = () => ok({ workflows: [], tasks: [], description: null })
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'New script' }))
  expect(await screen.findByText(/No task yet/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Run' }).disabled).toBe(true)
})

test('runs a task with inputs, once per data row, and opens the run', async () => {
  window.history.replaceState(null, '', '/#/scripts/hello')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe(HELLO))
  await screen.findByText(/1 task: hello/)
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText('Say hello.')).toBeTruthy()
  fireEvent.change(within(dialog).getByLabelText('who: str'), { target: { value: 'Ada' } })
  fireEvent.change(within(dialog).getByLabelText('Data rows (optional CSV)'), {
    target: { value: 'who\nada\ngrace' },
  })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Run' }))
  await waitFor(() => expect(window.location.hash).toBe('#/tasks/abc123'))
  expect(bodyOf('POST', '/api/runs')).toEqual({
    script: { source: HELLO, filename: 'hello.py' },
    task: 'hello',
    inputs: { who: 'Ada' },
    rows: [{ who: 'ada' }, { who: 'grace' }],
    browsers: ['chromium'],
  })
})

test('read-only Python scripts run by id', async () => {
  window.history.replaceState(null, '', '/#/scripts/check')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe('# check\n'))
  expect(editor().readOnly).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Run' }))
  await waitFor(() =>
    expect(bodyOf('POST', '/api/runs')).toEqual({ script: { id: 'check' }, task: 'check', browsers: ['chromium'] }),
  )
})

test('read-only workflows run by id, all or one, in the chosen browsers', async () => {
  window.history.replaceState(null, '', '/#/scripts/test_lut')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe('{"name": "TEST LUT"}'))
  expect(editor().readOnly).toBe(true)
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  expect(screen.getByText('read-only script')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  const dialog = await screen.findByRole('dialog')
  fireEvent.change(within(dialog).getByLabelText('Browsers'), { target: { value: 'chromium, firefox' } })
  fireEvent.change(within(dialog).getByLabelText('Variables'), { target: { value: 'user=ada' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Run' }))
  await waitFor(() =>
    expect(bodyOf('POST', '/api/runs')).toEqual({
      workflows: { id: 'test_lut' },
      inputs: { user: 'ada' },
      browsers: ['chromium', 'firefox'],
    }),
  )
})

test('duplicates a read-only script into a new one', async () => {
  window.history.replaceState(null, '', '/#/scripts/test_lut')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe('{"name": "TEST LUT"}'))
  fireEvent.click(screen.getByRole('button', { name: 'Duplicate' }))
  await waitFor(() => expect(screen.getByLabelText('Script name').value).toBe('test_lut-copy'))
  expect(editor().value).toBe('{"name": "TEST LUT"}')
  expect(editor().readOnly).toBe(false)
})

test('deletes a script after confirmation', async () => {
  window.history.replaceState(null, '', '/#/scripts/hello')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe(HELLO))
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  const dialog = await screen.findByRole('dialog')
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
  await waitFor(() =>
    expect(fetch.mock.calls.some(([url, options]) => url === '/api/scripts/hello' && options.method === 'DELETE')).toBe(true),
  )
  expect(await screen.findByText('Deleted hello.')).toBeTruthy()
})

test('the reference lists the Python API and inserts calls', async () => {
  window.history.replaceState(null, '', '/#/scripts/hello')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe(HELLO))
  fireEvent.click(screen.getByRole('button', { name: 'Reference' }))
  const panel = await screen.findByRole('region', { name: 'script reference' })
  expect(await within(panel).findByText('fill(selector: str, value: str) -> None')).toBeTruthy()
  expect(within(panel).getByText('url -> str')).toBeTruthy()
  expect(within(panel).getByText('nauto.TimeoutError')).toBeTruthy()
  expect(within(panel).getAllByText('Replace the value of selector (see Page.type).').length).toBeGreaterThan(0)
  fireEvent.change(within(panel).getByLabelText('search the python api'), { target: { value: 'fill' } })
  await waitFor(() => expect(within(panel).queryByText('url -> str')).toBeNull())
  fireEvent.click(within(panel).getByText('fill(selector: str, value: str) -> None'))
  fireEvent.click(await within(panel).findByRole('button', { name: 'insert page.fill' }))
  await waitFor(() => expect(editor().value).toContain('page.fill("selector", "value")'))
})

test('the reference shows actions for workflow formats', async () => {
  window.history.replaceState(null, '', '/#/scripts/test_lut')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe('{"name": "TEST LUT"}'))
  fireEvent.click(screen.getByRole('button', { name: 'Reference' }))
  const panel = await screen.findByRole('region', { name: 'script reference' })
  expect(await within(panel).findByText('click([selector])')).toBeTruthy()
  expect(within(panel).getByText('warn → log(level="warning")')).toBeTruthy()
})

test('read-only clusters hide editing', async () => {
  config = { ...CONFIG, editable: false }
  render(<App />)
  expect(await screen.findByText('Library (read-only)')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'New script' })).toBeNull()
  expect(screen.queryByText('My scripts')).toBeNull()
})
