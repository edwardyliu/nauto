import { useMemo, useState } from 'react'
import Accordion from '@mui/material/Accordion'
import AccordionDetails from '@mui/material/AccordionDetails'
import AccordionSummary from '@mui/material/AccordionSummary'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Divider from '@mui/material/Divider'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'

import { MONO } from '../theme.jsx'

const CODE = { fontFamily: MONO }

// Docstrings use reStructuredText roles and literals; show them as plain text.
const plain = (text) =>
  (text ?? '')
    .replace(/:(?:class|meth|func|attr|mod):`~?([^`]+)`/g, '$1')
    .replace(/``([^`]+)``/g, '$1')
    .replace(/::\n/g, ':\n')

const firstLine = (text) => plain(text).split('\n\n')[0].replace(/\s+/g, ' ').trim()

// Workflow actions: click([selector]), fill(selector, value) ... brackets mark arguments
// that may be left out.
export function signature(action) {
  const required = new Set(action.fields.filter((field) => field.required).map((field) => field.name))
  const positional = action.positional.map((raw) => {
    const name = raw.replace('?', '')
    return required.has(name) && !raw.endsWith('?') ? name : `[${name}]`
  })
  const named = action.fields
    .filter((field) => !action.positional.some((name) => name.replace('?', '') === field.name))
    .filter((field) => field.required)
    .map((field) => `${field.name}=…`)
  return `${action.name}(${[...positional, ...named].join(', ')})`
}

// A Python call to insert: page.click("selector"), page.browser.new_page(), page.url
export function pythonSnippet(owner, member) {
  if (member.kind === 'property') return `${owner}.${member.name}`
  return `${owner}.${member.name}(${member.snippet})`
}

function Entry({ title, summary, doc, onInsert, insertLabel }) {
  return (
    <Accordion sx={{ borderBottom: 1, borderColor: 'divider' }}>
      <AccordionSummary sx={{ px: 1, minHeight: 0, '& .MuiAccordionSummary-content': { my: 0.75, minWidth: 0 } }}>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="body2" sx={{ ...CODE, fontWeight: 600, overflowWrap: 'anywhere' }}>
            {title}
          </Typography>
          {summary && (
            <Typography variant="caption" color="text.secondary">
              {summary}
            </Typography>
          )}
        </Box>
      </AccordionSummary>
      <AccordionDetails sx={{ px: 1, pt: 0 }}>
        {doc && (
          <Typography variant="caption" component="div" sx={{ whiteSpace: 'pre-wrap', mb: 1 }}>
            {plain(doc)}
          </Typography>
        )}
        {onInsert && (
          <Button size="small" onClick={onInsert} aria-label={insertLabel}>
            Insert
          </Button>
        )}
      </AccordionDetails>
    </Accordion>
  )
}

function PythonReference({ reference, needle, onInsert }) {
  const matches = (...texts) => !needle || texts.some((text) => text.toLowerCase().includes(needle))
  const functions = reference.functions.filter((item) => matches(item.name, item.doc))
  return (
    <>
      {reference.classes.map((cls) => {
        const members = cls.members.filter((member) =>
          matches(`${cls.name}.${member.name}`, member.doc),
        )
        if (members.length === 0) return null
        return (
          <Box key={cls.name} sx={{ mb: 1.5 }} role="group" aria-label={`${cls.name} methods`}>
            <Typography variant="subtitle2" sx={{ mt: 1 }}>
              {cls.name}{' '}
              <Box component="span" sx={{ ...CODE, fontWeight: 400, color: 'text.secondary', fontSize: 12.5 }}>
                {cls.access}
              </Box>
            </Typography>
            {members.map((member) => (
              <Entry
                key={member.name}
                title={`${member.name}${member.signature}`}
                summary={firstLine(member.doc)}
                doc={member.doc}
                insertLabel={`insert ${cls.access}.${member.name}`}
                onInsert={onInsert && (() => onInsert(pythonSnippet(cls.access, member)))}
              />
            ))}
          </Box>
        )
      })}
      {functions.length > 0 && (
        <Box sx={{ mb: 1.5 }}>
          <Typography variant="subtitle2" sx={{ mt: 1 }}>
            Functions
          </Typography>
          {functions.map((item) => (
            <Entry
              key={item.name}
              title={`${item.name}${item.signature}`}
              summary={firstLine(item.doc)}
              doc={item.doc}
              insertLabel={`insert ${item.name}`}
              onInsert={
                onInsert && item.name !== 'nauto.task'
                  ? () => onInsert(`${item.name}(${item.snippet})`)
                  : undefined
              }
            />
          ))}
        </Box>
      )}
      {!needle && (
        <>
          <Divider sx={{ my: 1 }} />
          <Typography variant="subtitle2">Errors you can catch</Typography>
          {reference.errors.map((error) => (
            <Typography key={error.name} variant="caption" component="div" sx={{ mb: 0.5 }}>
              <Box component="span" sx={{ ...CODE, fontWeight: 600 }}>
                {error.name}
              </Box>
              {` — ${firstLine(error.doc)}`}
            </Typography>
          ))}
        </>
      )}
    </>
  )
}

function WorkflowReference({ reference, needle }) {
  const actions = reference.actions.filter(
    (action) => !needle || action.name.includes(needle) || action.summary.toLowerCase().includes(needle),
  )
  return (
    <>
      {actions.map((action) => (
        <Entry
          key={action.name}
          title={signature(action)}
          summary={action.summary}
          doc={action.fields
            .map(
              (field) =>
                `${field.name}${field.required ? ' (required)' : ` = ${JSON.stringify(field.default)}`}` +
                `${field.templated ? ' · ${…} allowed' : ''}${field.description ? ` — ${field.description}` : ''}`,
            )
            .join('\n')}
        />
      ))}
      <Divider sx={{ my: 1 }} />
      <Typography variant="subtitle2">Aliases</Typography>
      <Typography variant="caption" component="div" sx={{ ...CODE, mb: 1 }}>
        {reference.aliases
          .map((alias) => {
            const preset = Object.entries(alias.preset)
              .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
              .join(', ')
            return `${alias.name} → ${alias.target}${preset ? `(${preset})` : ''}`
          })
          .join('  ·  ')}
      </Typography>
    </>
  )
}

// Searchable reference: the Python API for Python scripts, the actions of the JSON, XML
// and CSV workflow formats otherwise. `reference` is GET /api/reference.
export default function ActionReference({ reference, format = 'python', onInsert }) {
  const [query, setQuery] = useState('')
  const needle = useMemo(() => query.trim().toLowerCase(), [query])
  if (!reference) {
    return <Typography color="text.secondary">Loading the reference…</Typography>
  }
  const python = format === 'python'
  return (
    <Box>
      <TextField
        size="small"
        fullWidth
        placeholder={python ? 'Search the Python API' : 'Search actions'}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        slotProps={{ htmlInput: { 'aria-label': python ? 'search the python api' : 'search actions' } }}
        sx={{ mb: 1 }}
      />
      <Box sx={{ maxHeight: 'calc(100vh - 170px)', overflow: 'auto' }}>
        {python ? (
          <PythonReference reference={reference.python} needle={needle} onInsert={onInsert} />
        ) : (
          <WorkflowReference reference={reference.workflows} needle={needle} />
        )}
      </Box>
    </Box>
  )
}
