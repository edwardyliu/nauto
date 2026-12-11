import { useState } from 'react'
import { afterEach, expect, test } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { parseDataRows } from '../rows.js'
import { AppTheme } from '../theme.jsx'
import { formatDuration } from '../status.js'
import CodeEditor from './CodeEditor.jsx'
import { describe as describeEvent } from './LogViewer.jsx'

afterEach(cleanup)

function Editor({ initial }) {
  const [value, setValue] = useState(initial)
  return <CodeEditor value={value} onChange={setValue} />
}

function caretAtEnd(element) {
  element.selectionStart = element.selectionEnd = element.value.length
}

test('the editor indents like a Python editor', async () => {
  render(
    <AppTheme>
      <Editor initial="if ok:" />
    </AppTheme>,
  )
  const area = screen.getByLabelText('script source')
  caretAtEnd(area)
  fireEvent.keyDown(area, { key: 'Enter' })
  await waitFor(() => expect(area.value).toBe('if ok:\n    '))
  caretAtEnd(area)
  fireEvent.keyDown(area, { key: 'Tab' })
  await waitFor(() => expect(area.value).toBe('if ok:\n        '))
})

test('log lines describe events', () => {
  expect(
    describeEvent({ kind: 'step_finished', step: 2, action: 'click', label: 'buy', status: 'failed', error: 'timed out' }),
  ).toEqual(['✗', 'step 3 click "buy" — timed out', 'failed'])
  expect(describeEvent({ kind: 'log', level: 'warning', message: 'careful' })).toEqual([
    'warning',
    'careful',
    'warning',
  ])
  expect(describeEvent({ kind: 'job_finished', status: 'passed', duration_ms: 1500 })[1]).toBe(
    'job passed in 1.5 s',
  )
  expect(describeEvent({ kind: 'artifact', type: 'snapshot', name: 'page.html', size: 2048 })[1]).toBe(
    'saved snapshot page.html (2.0 kB)',
  )
})

test('data rows come from CSV text', () => {
  expect(parseDataRows('')).toEqual([])
  expect(parseDataRows('user\nada\ngrace')).toEqual([{ user: 'ada' }, { user: 'grace' }])
  expect(parseDataRows('user, role\nada,admin\n\ngrace,dev\n')).toEqual([
    { user: 'ada', role: 'admin' },
    { user: 'grace', role: 'dev' },
  ])
  expect(() => parseDataRows('a,b\n"unterminated')).toThrow(/data rows/)
})

test('durations are human friendly', () => {
  expect(formatDuration(0.25)).toBe('250 ms')
  expect(formatDuration(12.34)).toBe('12.3 s')
  expect(formatDuration(125)).toBe('2 min 5 s')
  expect(formatDuration(null)).toBe('—')
})
