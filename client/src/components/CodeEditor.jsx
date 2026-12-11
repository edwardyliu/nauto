import { forwardRef, useImperativeHandle, useMemo, useRef } from 'react'
import Box from '@mui/material/Box'

const INDENT = '    '
const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'

function lineStart(text, line) {
  let offset = 0
  for (let current = 1; current < line; current += 1) {
    const next = text.indexOf('\n', offset)
    if (next === -1) return text.length
    offset = next + 1
  }
  return offset
}

// A plain textarea with line numbers and Python-friendly editing: Tab indents by four
// spaces, Enter keeps the indentation (one level deeper after a line ending in ":").
const CodeEditor = forwardRef(function CodeEditor(
  { value, onChange, readOnly = false, errorLine = null, label = 'script source', minLines = 22 },
  ref,
) {
  const area = useRef(null)
  const gutter = useRef(null)
  const lines = useMemo(() => Math.max(minLines, value.split('\n').length), [value, minLines])

  const replaceSelection = (text, cursorOffset = text.length) => {
    const element = area.current
    const start = element.selectionStart
    const end = element.selectionEnd
    const next = value.slice(0, start) + text + value.slice(end)
    onChange(next)
    requestAnimationFrame(() => {
      element.selectionStart = element.selectionEnd = start + cursorOffset
    })
  }

  useImperativeHandle(ref, () => ({
    focusLine(line, column = 1) {
      const element = area.current
      if (!element) return
      const offset = Math.min(value.length, lineStart(value, line) + Math.max(0, column - 1))
      element.focus()
      element.setSelectionRange(offset, offset)
      const lineHeight = 20
      element.scrollTop = Math.max(0, (line - 5) * lineHeight)
    },
    insert(text, cursorOffset) {
      if (readOnly || !area.current) return
      area.current.focus()
      replaceSelection(text, cursorOffset)
    },
  }))

  const onKeyDown = (event) => {
    if (readOnly) return
    const element = event.currentTarget
    if (event.key === 'Tab' && !event.ctrlKey && !event.altKey && !event.metaKey) {
      event.preventDefault()
      if (event.shiftKey) {
        const start = lineStart(value, value.slice(0, element.selectionStart).split('\n').length)
        if (value.startsWith(INDENT, start)) {
          const caret = element.selectionStart
          onChange(value.slice(0, start) + value.slice(start + INDENT.length))
          requestAnimationFrame(() => {
            element.selectionStart = element.selectionEnd = Math.max(start, caret - INDENT.length)
          })
        }
      } else {
        replaceSelection(INDENT)
      }
    } else if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.metaKey) {
      const before = value.slice(0, element.selectionStart)
      const current = before.slice(before.lastIndexOf('\n') + 1)
      let indent = current.match(/^[ \t]*/)[0]
      if (/:\s*(#.*)?$/.test(current)) indent += INDENT
      if (indent) {
        event.preventDefault()
        replaceSelection(`\n${indent}`)
      }
    }
  }

  return (
    <Box
      sx={{
        display: 'flex',
        border: 1,
        borderColor: 'divider',
        borderRadius: 1,
        overflow: 'hidden',
        bgcolor: readOnly ? 'grey.50' : 'background.paper',
        fontFamily: MONO,
        fontSize: 13,
        lineHeight: '20px',
      }}
    >
      <Box
        ref={gutter}
        aria-hidden
        sx={{
          py: 1,
          px: 1,
          minWidth: 44,
          textAlign: 'right',
          color: 'text.disabled',
          bgcolor: 'grey.100',
          userSelect: 'none',
          overflow: 'hidden',
          height: minLines * 20 + 16,
        }}
      >
        {Array.from({ length: lines }, (_, index) => (
          <div
            key={index}
            style={index + 1 === errorLine ? { color: '#d32f2f', fontWeight: 700 } : undefined}
          >
            {index + 1}
          </div>
        ))}
      </Box>
      <textarea
        ref={area}
        aria-label={label}
        value={value}
        readOnly={readOnly}
        spellCheck={false}
        autoCapitalize="off"
        autoComplete="off"
        wrap="off"
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        onScroll={(event) => {
          if (gutter.current) gutter.current.scrollTop = event.currentTarget.scrollTop
        }}
        style={{
          flex: 1,
          border: 0,
          outline: 'none',
          resize: 'none',
          padding: '8px 12px',
          height: minLines * 20 + 16,
          font: 'inherit',
          lineHeight: 'inherit',
          background: 'transparent',
          color: 'inherit',
          tabSize: 4,
          whiteSpace: 'pre',
          overflow: 'auto',
        }}
      />
    </Box>
  )
})

export default CodeEditor
