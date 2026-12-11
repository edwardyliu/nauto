import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import App from './App.jsx'
import { TEMPLATES } from './components/ScriptsView.jsx'
import { CONFIG, json, mockApi, ok, task } from './testing.js'

const SCRIPTS = [
  {
    id: 'hello',
    format: 'dsl',
    editable: true,
    modified: 1,
    error: null,
    workflows: [{ env: 'CUSTOM', name: 'hello', description: null, steps: 2 }],
  },
  {
    id: 'catalog/TEST/test_lut.json',
    format: 'json',
    editable: false,
    modified: 1,
    error: null,
    workflows: [{ env: 'TEST', name: 'TEST LUT', description: null, steps: 4 }],
  },
]
const HELLO = 'goto("https://example.com")\nlog("hi")\n'

let config
let validate

function routes() {
  return mockApi({
    'GET /api/keys': () => json([]),
    'GET /api/config': () => ok(config),
    'GET /api/tasks': () => ok([]),
    'GET /api/tasks/*': (url) =>
      url.includes('/events') ? ok({ events: [], next: '0' }) : ok({ ...task(), jobs: [] }),
    'GET /api/scripts': () => ok(SCRIPTS),
    'GET /api/scripts/hello': () => ok({ ...SCRIPTS[0], source: HELLO }),
    'GET /api/scripts/catalog/TEST/test_lut.json': () => ok({ ...SCRIPTS[1], source: '{"name": "TEST LUT"}' }),
    'POST /api/scripts/validate': (url, options) => validate(JSON.parse(options.body)),
    'PUT /api/scripts/*': (url, options) => {
      const body = JSON.parse(options.body)
      const id = decodeURIComponent(url.split('/').pop())
      return ok({ id, format: body.format, editable: true, modified: 2, error: null, workflows: [] }, 201)
    },
    'DELETE /api/scripts/*': () => ok({ id: 'hello' }),
    'POST /api/run': () => ok({ job_id: 'abc123', task_id: 'abc123' }, 202),
    'GET /api/actions': () =>
      ok({
        actions: [
          {
            name: 'click',
            summary: 'Click an element.',
            description: 'Click an element.',
            positional: ['selector'],
            fields: [{ name: 'selector', required: false, default: null, description: 'Element.', templated: true }],
          },
          {
            name: 'fill',
            summary: 'Replace an input value.',
            description: '',
            positional: ['selector', 'value'],
            fields: [
              { name: 'selector', required: true, default: null, description: '', templated: true },
              { name: 'value', required: true, default: null, description: 'New value.', templated: true },
            ],
          },
        ],
        aliases: [{ name: 'warn', target: 'log', preset: { level: 'warning' } }],
        builtins: ['len', 'range'],
        methods: { str: ['upper'], list: ['append'], dict: ['get'] },
      }),
  })
}

beforeEach(() => {
  config = CONFIG
  validate = () => ok({ workflows: [{ env: 'CUSTOM', name: 'script', description: null, steps: 3 }] })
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

test('creates, validates and saves a new Python-like script', async () => {
  render(<App />)
  expect(await screen.findByText('My scripts')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'New script' }))
  await waitFor(() => expect(editor().value).toBe(TEMPLATES.dsl))
  expect(await screen.findByText(/1 workflow: CUSTOM\/script \(3 steps\)/)).toBeTruthy()

  fireEvent.change(screen.getByLabelText('Script name'), { target: { value: 'my-check' } })
  fireEvent.change(editor(), { target: { value: HELLO } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(bodyOf('PUT', '/api/scripts/my-check')).toEqual({ format: 'dsl', source: HELLO }))
  expect(await screen.findByText('Saved my-check.')).toBeTruthy()
  await waitFor(() => expect(window.location.hash).toBe('#/scripts/my-check'))
})

test('shows compile errors with their line', async () => {
  validate = () => json({ status: 'error', message: 'script.nauto:2:1: did you mean click?', line: 2, column: 1 }, 400)
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'New script' }))
  expect(await screen.findByText(/did you mean click\?/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Go to line 2' })).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Run' }).disabled).toBe(true)
})

test('runs the edited script once per data row and opens the task', async () => {
  window.history.replaceState(null, '', '/#/scripts/hello')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe(HELLO))
  await screen.findByText(/1 workflow/)
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  const dialog = await screen.findByRole('dialog')
  fireEvent.change(within(dialog).getByLabelText('Variables'), { target: { value: 'base=https://a.example' } })
  fireEvent.change(within(dialog).getByLabelText('Data rows (optional CSV)'), {
    target: { value: 'user\nada\ngrace' },
  })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Run' }))
  await waitFor(() => expect(window.location.hash).toBe('#/tasks/abc123'))
  expect(bodyOf('POST', '/api/run')).toEqual({
    script: { format: 'dsl', source: HELLO, name: 'hello' },
    variables: 'base=https://a.example',
    rows: [{ user: 'ada' }, { user: 'grace' }],
  })
})

test('catalog scripts are read-only and run by workflow name', async () => {
  window.history.replaceState(null, '', '/#/scripts/catalog/TEST/test_lut.json')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe('{"name": "TEST LUT"}'))
  expect(editor().readOnly).toBe(true)
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  expect(screen.getByText('read-only catalog script')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Run' }))
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Run' }))
  await waitFor(() =>
    expect(bodyOf('POST', '/api/run')).toEqual({ workflow: { env: 'TEST', name: 'TEST LUT' }, variables: '' }),
  )
})

test('duplicates a catalog script into the library', async () => {
  window.history.replaceState(null, '', '/#/scripts/catalog/TEST/test_lut.json')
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

test('the reference lists actions and inserts them into the script', async () => {
  window.history.replaceState(null, '', '/#/scripts/hello')
  render(<App />)
  await waitFor(() => expect(editor().value).toBe(HELLO))
  fireEvent.click(screen.getByRole('button', { name: 'Reference' }))
  const panel = await screen.findByRole('region', { name: 'action reference' })
  expect(await within(panel).findByText('fill(selector, value)')).toBeTruthy()
  expect(within(panel).getByText('click([selector])')).toBeTruthy()
  expect(within(panel).getByText('len()')).toBeTruthy()
  fireEvent.change(within(panel).getByLabelText('search actions'), { target: { value: 'fill' } })
  await waitFor(() => expect(within(panel).queryByText('click([selector])')).toBeNull())
  fireEvent.click(within(panel).getByText('fill(selector, value)'))
  fireEvent.click(await within(panel).findByRole('button', { name: 'Insert' }))
  await waitFor(() => expect(editor().value).toContain('fill("", "")\n'))
})

test('read-only services hide editing', async () => {
  config = { ...CONFIG, editable: false }
  render(<App />)
  expect(await screen.findByText('Catalog (read-only)')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'New script' })).toBeNull()
  expect(screen.queryByText('My scripts')).toBeNull()
})
