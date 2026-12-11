import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import App from './App.jsx'

const catalog = [
  { env: 'TEST', name: 'TEST LUT' },
  { env: 'TEST', name: 'TEST MOUSE' },
]

beforeEach(() => {
  globalThis.fetch = vi.fn(async (url, options = {}) => {
    if (url === '/api/keys') {
      return new Response(JSON.stringify(catalog), { status: 200 })
    }
    if (url === '/api/job' && options.method === 'POST') {
      const body = JSON.parse(options.body)
      if (!body.receipt.includes('@')) {
        return new Response(JSON.stringify({ status: 'error', message: 'invalid request: receipt' }), {
          status: 400,
        })
      }
      return new Response(JSON.stringify({ status: 'success', data: { job_id: 'abc123' } }), {
        status: 202,
      })
    }
    return new Response('{}', { status: 404 })
  })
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
