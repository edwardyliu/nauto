import { useMemo, useState } from 'react'
import Accordion from '@mui/material/Accordion'
import AccordionDetails from '@mui/material/AccordionDetails'
import AccordionSummary from '@mui/material/AccordionSummary'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Chip from '@mui/material/Chip'
import Divider from '@mui/material/Divider'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'

const MONO = { fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace' }

// click([selector]), fill(selector, value), type([selector], text): brackets mark
// arguments that may be left out.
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

function snippet(action) {
  const required = action.positional.filter((name) => !name.endsWith('?'))
  const args = required.map(() => '""').join(', ')
  return `${action.name}(${args})`
}

// Searchable list of actions, aliases, built-in functions and methods.
export default function ActionReference({ reference, onInsert }) {
  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const actions = useMemo(
    () =>
      (reference?.actions ?? []).filter(
        (action) =>
          !needle ||
          action.name.includes(needle) ||
          action.summary.toLowerCase().includes(needle),
      ),
    [reference, needle],
  )
  if (!reference) {
    return <Typography color="text.secondary">Loading the reference…</Typography>
  }
  return (
    <Box>
      <TextField
        size="small"
        fullWidth
        placeholder="Search actions"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        slotProps={{ htmlInput: { 'aria-label': 'search actions' } }}
        sx={{ mb: 1 }}
      />
      <Box sx={{ maxHeight: 520, overflow: 'auto' }}>
        {actions.map((action) => (
          <Accordion key={action.name} disableGutters elevation={0} sx={{ '&:before': { display: 'none' } }}>
            <AccordionSummary sx={{ px: 1, minHeight: 0, '& .MuiAccordionSummary-content': { my: 0.75 } }}>
              <Box>
                <Typography variant="body2" sx={{ ...MONO, fontWeight: 600 }}>
                  {signature(action)}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  {action.summary}
                </Typography>
              </Box>
            </AccordionSummary>
            <AccordionDetails sx={{ px: 1, pt: 0 }}>
              {action.fields.map((field) => (
                <Typography key={field.name} variant="caption" component="div" sx={{ mb: 0.5 }}>
                  <Box component="span" sx={{ ...MONO, fontWeight: 600 }}>
                    {field.name}
                  </Box>
                  {field.required ? ' (required)' : ` = ${JSON.stringify(field.default)}`}
                  {field.templated ? ' · ${…} allowed' : ''}
                  {field.description ? ` — ${field.description}` : ''}
                </Typography>
              ))}
              {onInsert && (
                <Button size="small" onClick={() => onInsert(snippet(action))}>
                  Insert
                </Button>
              )}
            </AccordionDetails>
          </Accordion>
        ))}
        <Divider sx={{ my: 1 }} />
        <Typography variant="subtitle2">Aliases</Typography>
        <Typography variant="caption" component="div" sx={{ ...MONO, mb: 1 }}>
          {reference.aliases
            .map((alias) => {
              const preset = Object.entries(alias.preset)
                .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
                .join(', ')
              return `${alias.name} → ${alias.target}${preset ? `(${preset})` : ''}`
            })
            .join('  ·  ')}
        </Typography>
        <Typography variant="subtitle2">Built-in functions</Typography>
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, my: 0.5 }}>
          {reference.builtins.map((name) => (
            <Chip key={name} size="small" label={`${name}()`} sx={MONO} />
          ))}
        </Box>
        {Object.entries(reference.methods).map(([kind, names]) => (
          <Typography key={kind} variant="caption" component="div" sx={{ mt: 0.5 }}>
            <strong>{kind} methods:</strong>{' '}
            <Box component="span" sx={MONO}>
              {names.join(', ')}
            </Box>
          </Typography>
        ))}
      </Box>
    </Box>
  )
}
