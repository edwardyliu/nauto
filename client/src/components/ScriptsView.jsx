import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import AddRounded from '@mui/icons-material/AddRounded'
import CheckCircleRounded from '@mui/icons-material/CheckCircleRounded'
import CodeRounded from '@mui/icons-material/CodeRounded'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded'
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded'
import MenuBookRounded from '@mui/icons-material/MenuBookRounded'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import RuleRounded from '@mui/icons-material/RuleRounded'
import SaveRounded from '@mui/icons-material/SaveRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import CircularProgress from '@mui/material/CircularProgress'
import Dialog from '@mui/material/Dialog'
import DialogActions from '@mui/material/DialogActions'
import DialogContent from '@mui/material/DialogContent'
import DialogTitle from '@mui/material/DialogTitle'
import Drawer from '@mui/material/Drawer'
import IconButton from '@mui/material/IconButton'
import InputAdornment from '@mui/material/InputAdornment'
import Link from '@mui/material/Link'
import List from '@mui/material/List'
import ListItemButton from '@mui/material/ListItemButton'
import ListSubheader from '@mui/material/ListSubheader'
import MenuItem from '@mui/material/MenuItem'
import Paper from '@mui/material/Paper'
import TextField from '@mui/material/TextField'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'

import {
  deleteScript,
  fetchReference,
  fetchScript,
  fetchScripts,
  saveScript,
  validateScript,
} from '../api.js'
import { MONO, paletteColor } from '../theme.jsx'
import ActionReference from './ActionReference.jsx'
import CodeEditor from './CodeEditor.jsx'
import EmptyState from './EmptyState.jsx'
import PageHeader from './PageHeader.jsx'
import RunDialog from './RunDialog.jsx'

export const FORMATS = {
  python: 'Python (.py)',
  json: 'JSON',
  xml: 'XML',
  csv: 'CSV',
  tsv: 'TSV',
}

const PYTHON_TEMPLATE = `"""Describe what this script does."""

import nauto


@nauto.task
def check_title(page: nauto.Page, url: str = "https://example.com") -> str:
    """Open a page, check its title and return it."""
    page.goto(url)
    page.assert_title("Example Domain")
    title = page.title()
    nauto.log(f"the title is {title!r}")
    return title


if __name__ == "__main__":
    nauto.main()  # the same file runs locally: python script.py
`

export const TEMPLATES = {
  python: PYTHON_TEMPLATE,
  json: '{\n  "description": "Describe what this script does.",\n  "steps": [\n    { "action": "goto", "url": "https://example.com" },\n    { "action": "assert_title", "title": "Example Domain" },\n    { "action": "log", "message": "the title is right" }\n  ]\n}\n',
  xml: '<?xml version="1.0" encoding="utf-8"?>\n<workflow description="Describe what this script does.">\n  <goto url="https://example.com"/>\n  <assert_title title="Example Domain"/>\n  <log message="the title is right"/>\n</workflow>\n',
  csv: 'action,target,value\ngoto,https://example.com\nassert_title,Example Domain\nlog,the title is right\n',
  tsv: 'action\ttarget\tvalue\ngoto\thttps://example.com\nassert_title\tExample Domain\nlog\tthe title is right\n',
}

const NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/

function blank(format = 'python') {
  return { id: '', format, source: TEMPLATES[format], editable: true, isNew: true, workflows: [], tasks: [] }
}

function slug(text) {
  return text
    .toLowerCase()
    .replace(/\.[a-z]+$/, '')
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 56)
}

const BADGES = { python: 'PY', json: 'JSON', xml: 'XML', csv: 'CSV', tsv: 'TSV' }

// buy(sku, qty=1): a task and its inputs as people write them.
export function taskSignature(task) {
  const params = task.params.map((param) => (param.required ? param.name : `${param.name}=${param.default}`))
  if (task.accepts_any) params.push('**inputs')
  return `${task.name}(${params.join(', ')})`
}

function contents(item) {
  if (item.format === 'python') {
    return item.tasks?.length ? item.tasks.map((task) => task.name).join(', ') : 'no tasks'
  }
  return item.workflows.map((wf) => `${wf.env}/${wf.name}`).join(', ') || 'no workflows'
}

function FormatBadge({ format }) {
  return (
    <Box
      component="span"
      sx={{
        px: 0.75,
        py: 0.1,
        borderRadius: '6px',
        fontSize: 10.5,
        fontWeight: 700,
        letterSpacing: '0.04em',
        color: 'text.secondary',
        border: 1,
        borderColor: 'divider',
        flexShrink: 0,
      }}
    >
      {BADGES[format] ?? format}
    </Box>
  )
}

// The compile result under the editor: checking, the workflows found, or the problem.
function Problems({ check, onGoto }) {
  if (!check) return null
  const base = {
    display: 'flex',
    alignItems: 'flex-start',
    gap: 1,
    px: 1.5,
    py: 1,
    borderRadius: '10px',
    fontSize: 13.5,
    border: 1,
  }
  if (check.pending) {
    return (
      <Box sx={{ ...base, borderColor: 'divider', color: 'text.secondary' }}>
        <CircularProgress size={14} sx={{ mt: 0.25 }} />
        Checking…
      </Box>
    )
  }
  if (check.error) {
    return (
      <Box
        role="alert"
        sx={(theme) => ({
          ...base,
          borderColor: theme.alpha(paletteColor(theme, 'status.failed'), 0.4),
          bgcolor: theme.alpha(paletteColor(theme, 'status.failed'), 0.08),
        })}
      >
        <ErrorOutlineRounded sx={(theme) => ({ fontSize: 18, mt: 0.1, color: paletteColor(theme, 'status.failed') })} />
        <Box sx={{ flex: 1, minWidth: 0, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', fontFamily: MONO, fontSize: 12.5 }}>
          {check.error}
        </Box>
        {check.line ? (
          <Link component="button" variant="body2" onClick={() => onGoto(check.line, check.column)} sx={{ flexShrink: 0, fontWeight: 600 }}>
            Go to line {check.line}
          </Link>
        ) : null}
      </Box>
    )
  }
  const workflows = check.workflows ?? []
  const tasks = check.tasks ?? []
  const summary =
    check.format === 'python'
      ? tasks.length === 0
        ? 'No task yet: decorate a function with @nauto.task to run it.'
        : `${tasks.length === 1 ? '1 task' : `${tasks.length} tasks`}: ${tasks.map(taskSignature).join(', ')}`
      : `${workflows.length === 1 ? '1 workflow' : `${workflows.length} workflows`}: ${workflows
          .map((wf) => `${wf.env}/${wf.name} (${wf.steps} steps)`)
          .join(', ')}`
  return (
    <Box
      sx={(theme) => ({
        ...base,
        borderColor: theme.alpha(paletteColor(theme, 'status.passed'), 0.35),
        bgcolor: theme.alpha(paletteColor(theme, 'status.passed'), 0.07),
      })}
    >
      <CheckCircleRounded sx={(theme) => ({ fontSize: 18, mt: 0.1, color: paletteColor(theme, 'status.passed') })} />
      <span>{summary}</span>
    </Box>
  )
}

export default function ScriptsView({ config, selectedId, onSelect, onQueued, onNotice, onCatalogChanged }) {
  const [scripts, setScripts] = useState(null)
  const [script, setScript] = useState(null)
  const [source, setSource] = useState('')
  const [format, setFormat] = useState('python')
  const [name, setName] = useState('')
  const [check, setCheck] = useState(null)
  const [query, setQuery] = useState('')
  const [reference, setReference] = useState(null)
  const [showReference, setShowReference] = useState(false)
  const [running, setRunning] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [busy, setBusy] = useState(false)
  const editor = useRef(null)
  const draft = useRef(null)
  const editable = Boolean(config?.editable)

  const dirty = script !== null && (source !== script.source || format !== script.format)

  const loadList = useCallback(async () => {
    try {
      setScripts(await fetchScripts())
    } catch (error) {
      onNotice({ severity: 'error', message: error.message })
      setScripts([])
    }
  }, [onNotice])

  useEffect(() => {
    loadList()
  }, [loadList])

  const open = useCallback((next, presetName = '') => {
    setScript(next)
    setSource(next.source)
    setFormat(next.format)
    setName(next.isNew ? presetName : next.id)
    setCheck(null)
  }, [])

  // Load the script named in the URL (or start a new one).
  useEffect(() => {
    let cancelled = false
    if (!selectedId) {
      setScript(null)
      return undefined
    }
    if (selectedId === 'new') {
      const pending = draft.current
      draft.current = null
      open(pending?.script ?? blank(), pending?.name ?? '')
      return undefined
    }
    fetchScript(selectedId)
      .then((detail) => !cancelled && open({ ...detail, isNew: false }))
      .catch((error) => {
        if (!cancelled) onNotice({ severity: 'error', message: error.message })
      })
    return () => {
      cancelled = true
    }
  }, [selectedId, open, onNotice])

  // Validate as the user types.
  useEffect(() => {
    if (!script) return undefined
    setCheck((current) => (current && !current.pending ? { ...current, pending: true } : { pending: true }))
    const timer = setTimeout(async () => {
      try {
        const result = await validateScript({ format, source, name: name && NAME.test(name) ? name : 'script' })
        setCheck({ format, workflows: result.workflows, tasks: result.tasks ?? [] })
      } catch (error) {
        setCheck({ error: error.message, line: error.details?.line, column: error.details?.column })
      }
    }, 500)
    return () => clearTimeout(timer)
  }, [script, source, format, name])

  useEffect(() => {
    if (showReference && !reference) {
      fetchReference()
        .then(setReference)
        .catch((error) => onNotice({ severity: 'error', message: error.message }))
    }
  }, [showReference, reference, onNotice])

  const guard = () => !dirty || window.confirm('Discard your unsaved changes?')

  const save = async () => {
    const id = script.isNew ? name : script.id
    if (!NAME.test(id)) {
      onNotice({ severity: 'error', message: "Name the script: lowercase letters, digits, '-' and '_'." })
      return
    }
    setBusy(true)
    try {
      const saved = await saveScript(id, { format, source })
      onNotice({ severity: 'success', message: `Saved ${saved.id}.` })
      setScript({ ...saved, source, format, isNew: false })
      await loadList()
      onCatalogChanged()
      if (script.isNew) onSelect(saved.id)
    } catch (error) {
      onNotice({ severity: 'error', message: error.message })
      if (error.details?.line) setCheck({ error: error.message, line: error.details.line, column: error.details.column })
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    setConfirmDelete(false)
    setBusy(true)
    try {
      await deleteScript(script.id)
      onNotice({ severity: 'success', message: `Deleted ${script.id}.` })
      setScript(null)
      await loadList()
      onCatalogChanged()
      onSelect(null)
    } catch (error) {
      onNotice({ severity: 'error', message: error.message })
    } finally {
      setBusy(false)
    }
  }

  const duplicate = () => {
    const base = slug(script.id.split('/').pop() || 'script')
    draft.current = { script: { ...blank(format), source }, name: `${base}-copy` }
    onSelect('new')
  }

  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const visible = (scripts ?? []).filter(
      (item) =>
        !needle ||
        item.id.toLowerCase().includes(needle) ||
        item.workflows.some((wf) => wf.name.toLowerCase().includes(needle)) ||
        (item.tasks ?? []).some((task) => task.name.toLowerCase().includes(needle)),
    )
    return {
      mine: visible.filter((item) => item.editable),
      catalog: visible.filter((item) => !item.editable),
    }
  }, [scripts, query])

  const readOnly = !script?.editable || !editable
  // Library scripts run as edited (saved or not); catalog scripts run by workflow name
  // (JSON/XML/CSV) or by id (Python).
  const runsSource = Boolean(script?.editable) && editable
  const python = format === 'python'
  const tasks = (check?.format === 'python' && !check.pending ? check.tasks : null) ?? script?.tasks ?? []
  const runnable =
    script &&
    (runsSource
      ? Boolean(source.trim()) && (!python || tasks.length > 0)
      : python
        ? tasks.length > 0
        : script.workflows.length > 0)

  const listItem = (item) => (
    <ListItemButton
      key={item.id}
      selected={item.id === selectedId}
      onClick={() => guard() && onSelect(item.id)}
      sx={{ alignItems: 'flex-start', gap: 1, py: 1, mb: 0.5 }}
    >
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography sx={{ fontFamily: MONO, fontSize: 13, fontWeight: 600 }} noWrap>
          {item.editable ? item.id : item.id.replace(/^catalog\//, '')}
        </Typography>
        <Typography
          variant="caption"
          component="div"
          noWrap
          sx={(theme) => ({ color: item.error ? paletteColor(theme, 'status.failed') : 'text.secondary' })}
        >
          {item.error ? `problem: ${item.error}` : contents(item)}
        </Typography>
      </Box>
      <FormatBadge format={item.format} />
    </ListItemButton>
  )

  const groupTitle = (title) => (
    <ListSubheader
      disableSticky
      sx={{ bgcolor: 'transparent', lineHeight: 2.6, fontSize: 11.5, fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase', px: 1 }}
    >
      {title}
    </ListSubheader>
  )

  return (
    <>
      <PageHeader
        title="Scripts"
        subtitle={
          editable
            ? 'Write, check and run Python scripts, the same ones nauto runs on your machine. JSON, XML and CSV workflows work too; the Reference lists every method.'
            : 'Read and run the catalog\'s scripts. This service is read-only: set NAUTO_SCRIPTS_DIR to create and edit scripts here.'
        }
        actions={
          editable && (
            <Button variant="contained" startIcon={<AddRounded />} onClick={() => guard() && onSelect('new')}>
              New script
            </Button>
          )
        }
      />
      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', md: '300px minmax(0, 1fr)' }, alignItems: 'start' }}>
        <Paper variant="outlined" sx={{ borderRadius: '14px', overflow: 'hidden' }}>
          <Box sx={{ p: 1.5, borderBottom: 1, borderColor: 'divider' }}>
            <TextField
              size="small"
              fullWidth
              placeholder="Search scripts"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              slotProps={{
                htmlInput: { 'aria-label': 'search scripts' },
                input: {
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchRounded fontSize="small" />
                    </InputAdornment>
                  ),
                },
              }}
            />
          </Box>
          <List dense sx={{ maxHeight: 640, overflow: 'auto', px: 1, py: 0.5 }}>
            {editable && groupTitle('My scripts')}
            {editable && groups.mine.map(listItem)}
            {editable && scripts && groups.mine.length === 0 && (
              <Typography variant="body2" color="text.secondary" sx={{ px: 1, pb: 1 }}>
                None yet: start one with New script.
              </Typography>
            )}
            {groupTitle('Catalog (read-only)')}
            {groups.catalog.map(listItem)}
          </List>
        </Paper>

        {script ? (
          <Paper variant="outlined" sx={{ borderRadius: '14px', overflow: 'hidden', minWidth: 0 }}>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5, px: 2, py: 1.5, borderBottom: 1, borderColor: 'divider' }}>
              <TextField
                size="small"
                label="Script name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                disabled={!script.isNew}
                error={script.isNew && name !== '' && !NAME.test(name)}
                sx={{ width: 220 }}
                slotProps={{ htmlInput: { style: { fontFamily: MONO, fontSize: 13.5 } } }}
              />
              <TextField
                size="small"
                select
                label="Format"
                value={format}
                disabled={readOnly}
                onChange={(event) => {
                  const next = event.target.value
                  if (source === TEMPLATES[format]) setSource(TEMPLATES[next])
                  setFormat(next)
                }}
                sx={{ width: 190 }}
              >
                {Object.entries(FORMATS).map(([value, label]) => (
                  <MenuItem key={value} value={value}>
                    {label}
                  </MenuItem>
                ))}
              </TextField>
              {!script.editable && (
                <Box component="span" sx={{ fontSize: 12.5, fontWeight: 600, color: 'text.secondary', px: 1, py: 0.25, borderRadius: 999, bgcolor: 'surface.sunken', border: 1, borderColor: 'divider' }}>
                  read-only catalog script
                </Box>
              )}
              {dirty && (
                <Box
                  component="span"
                  sx={(theme) => ({ fontSize: 12.5, fontWeight: 600, px: 1, py: 0.25, borderRadius: 999, color: 'text.primary', bgcolor: theme.alpha(theme.vars.palette.warning.main, 0.18), border: 1, borderColor: theme.alpha(theme.vars.palette.warning.main, 0.45) })}
                >
                  unsaved
                </Box>
              )}
              <Box sx={{ flex: 1 }} />
              <Button startIcon={<MenuBookRounded />} onClick={() => setShowReference(true)}>
                Reference
              </Button>
            </Box>

            <Box sx={{ p: 2, display: 'grid', gap: 1.5 }}>
              <CodeEditor
                ref={editor}
                value={source}
                onChange={setSource}
                readOnly={readOnly}
                errorLine={check?.error ? check.line : null}
              />
              <Problems check={check} onGoto={(line, column) => editor.current?.focusLine(line, column)} />
            </Box>

            <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1, px: 2, py: 1.5, borderTop: 1, borderColor: 'divider', bgcolor: 'surface.sunken' }}>
              {!readOnly && (
                <Button variant="outlined" startIcon={<SaveRounded />} disabled={busy || (!dirty && !script.isNew)} onClick={save}>
                  Save
                </Button>
              )}
              <Button
                variant="contained"
                startIcon={<PlayArrowRounded />}
                disabled={busy || !runnable || Boolean(check?.error)}
                onClick={() => setRunning(true)}
              >
                Run
              </Button>
              <Button
                startIcon={<RuleRounded />}
                onClick={async () => {
                  try {
                    const result = await validateScript({ format, source, name: NAME.test(name) ? name : 'script' })
                    setCheck({ format, workflows: result.workflows, tasks: result.tasks ?? [] })
                  } catch (error) {
                    setCheck({ error: error.message, line: error.details?.line, column: error.details?.column })
                  }
                }}
              >
                Validate
              </Button>
              <Box sx={{ flex: 1 }} />
              {editable && !script.isNew && (
                <Button startIcon={<ContentCopyOutlined />} onClick={duplicate}>
                  Duplicate
                </Button>
              )}
              {!readOnly && !script.isNew && (
                <Button color="error" startIcon={<DeleteOutlineRounded />} disabled={busy} onClick={() => setConfirmDelete(true)}>
                  Delete
                </Button>
              )}
            </Box>
          </Paper>
        ) : (
          <Paper variant="outlined" sx={{ borderRadius: '14px' }}>
            <EmptyState
              icon={CodeRounded}
              title={editable ? 'Pick a script, or start a new one' : 'Pick a script to read or run it'}
              actions={
                editable && (
                  <Button variant="outlined" startIcon={<AddRounded />} onClick={() => onSelect('new')}>
                    Start a script
                  </Button>
                )
              }
            >
              A script is plain Python: a function marked with @nauto.task gets a browser page
              and its inputs, then goes to pages, clicks, fills in forms and reads what it needs. It
              runs here, in parallel once per data row, or on your machine with nauto run.
            </EmptyState>
          </Paper>
        )}
      </Box>

      <Drawer anchor="right" open={showReference} onClose={() => setShowReference(false)}>
        <Box sx={{ width: { xs: 340, sm: 520 }, p: 2.5 }} role="region" aria-label="script reference">
          <Box sx={{ display: 'flex', alignItems: 'center', mb: 2 }}>
            <Typography variant="h6" sx={{ flex: 1 }}>
              Reference
            </Typography>
            <Tooltip title="Close">
              <IconButton aria-label="close reference" onClick={() => setShowReference(false)}>
                <CloseRounded />
              </IconButton>
            </Tooltip>
          </Box>
          <ActionReference
            reference={reference}
            format={format}
            onInsert={
              !readOnly && python
                ? (text) => {
                    const quote = text.indexOf('"')
                    editor.current?.insert(text, quote >= 0 ? quote + 1 : text.length)
                    setShowReference(false)
                  }
                : undefined
            }
          />
        </Box>
      </Drawer>

      {script && running && (
        <RunDialog
          open
          title={script.isNew ? name || 'new script' : script.id.replace(/^catalog\//, '')}
          email={config?.email}
          script={runsSource ? { format, source, name: NAME.test(name) ? name : 'script' } : null}
          scriptId={!runsSource && python ? script.id : null}
          workflows={script.workflows}
          tasks={python ? tasks : null}
          onClose={() => setRunning(false)}
          onQueued={(taskId) => {
            setRunning(false)
            onQueued(taskId)
          }}
        />
      )}

      <Dialog open={confirmDelete} onClose={() => setConfirmDelete(false)}>
        <DialogTitle>Delete {script?.id}?</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary">
            The script file is removed from the library (with its tasks or workflows).
            Running tasks are not affected. This cannot be undone.
          </Typography>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2.5 }}>
          <Button onClick={() => setConfirmDelete(false)}>Cancel</Button>
          <Button color="error" variant="contained" onClick={remove}>
            Delete
          </Button>
        </DialogActions>
      </Dialog>
    </>
  )
}
