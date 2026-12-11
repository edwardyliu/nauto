import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import AddIcon from '@mui/icons-material/Add'
import ContentCopyIcon from '@mui/icons-material/ContentCopy'
import DeleteIcon from '@mui/icons-material/Delete'
import MenuBookIcon from '@mui/icons-material/MenuBook'
import PlayArrowIcon from '@mui/icons-material/PlayArrow'
import RuleIcon from '@mui/icons-material/Rule'
import SaveIcon from '@mui/icons-material/Save'
import Alert from '@mui/material/Alert'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Chip from '@mui/material/Chip'
import Dialog from '@mui/material/Dialog'
import DialogActions from '@mui/material/DialogActions'
import DialogContent from '@mui/material/DialogContent'
import DialogTitle from '@mui/material/DialogTitle'
import Drawer from '@mui/material/Drawer'
import Link from '@mui/material/Link'
import List from '@mui/material/List'
import ListItemButton from '@mui/material/ListItemButton'
import ListItemText from '@mui/material/ListItemText'
import ListSubheader from '@mui/material/ListSubheader'
import MenuItem from '@mui/material/MenuItem'
import Paper from '@mui/material/Paper'
import Stack from '@mui/material/Stack'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'

import {
  deleteScript,
  fetchReference,
  fetchScript,
  fetchScripts,
  saveScript,
  validateScript,
} from '../api.js'
import ActionReference from './ActionReference.jsx'
import CodeEditor from './CodeEditor.jsx'
import RunDialog from './RunDialog.jsx'

export const FORMATS = {
  dsl: 'Python-like (.nauto)',
  json: 'JSON',
  xml: 'XML',
  csv: 'CSV',
  tsv: 'TSV',
}

export const TEMPLATES = {
  dsl: '"""Describe what this script does."""\n\ngoto("https://example.com")\nassert_title("Example Domain")\nlog("the title is right")\n',
  json: '{\n  "description": "Describe what this script does.",\n  "steps": [\n    { "action": "goto", "url": "https://example.com" },\n    { "action": "assert_title", "title": "Example Domain" },\n    { "action": "log", "message": "the title is right" }\n  ]\n}\n',
  xml: '<?xml version="1.0" encoding="utf-8"?>\n<workflow description="Describe what this script does.">\n  <goto url="https://example.com"/>\n  <assert_title title="Example Domain"/>\n  <log message="the title is right"/>\n</workflow>\n',
  csv: 'action,target,value\ngoto,https://example.com\nassert_title,Example Domain\nlog,the title is right\n',
  tsv: 'action\ttarget\tvalue\ngoto\thttps://example.com\nassert_title\tExample Domain\nlog\tthe title is right\n',
}

const NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/

function blank(format = 'dsl') {
  return { id: '', format, source: TEMPLATES[format], editable: true, isNew: true, workflows: [] }
}

function slug(text) {
  return text
    .toLowerCase()
    .replace(/\.[a-z]+$/, '')
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 56)
}

function Problems({ check, onGoto }) {
  if (!check) return null
  if (check.pending) {
    return <Typography variant="body2" color="text.secondary">Checking…</Typography>
  }
  if (check.error) {
    return (
      <Alert severity="error" sx={{ whiteSpace: 'pre-wrap' }}>
        {check.error}
        {check.line ? (
          <>
            {' '}
            <Link component="button" variant="body2" onClick={() => onGoto(check.line, check.column)}>
              Go to line {check.line}
            </Link>
          </>
        ) : null}
      </Alert>
    )
  }
  const workflows = check.workflows ?? []
  return (
    <Alert severity="success">
      {workflows.length === 1 ? '1 workflow' : `${workflows.length} workflows`}:{' '}
      {workflows.map((wf) => `${wf.env}/${wf.name} (${wf.steps} steps)`).join(', ')}
    </Alert>
  )
}

export default function ScriptsView({ config, selectedId, onSelect, onQueued, onNotice, onCatalogChanged }) {
  const [scripts, setScripts] = useState(null)
  const [script, setScript] = useState(null)
  const [source, setSource] = useState('')
  const [format, setFormat] = useState('dsl')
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
        setCheck({ workflows: result.workflows })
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
        item.workflows.some((wf) => wf.name.toLowerCase().includes(needle)),
    )
    return {
      mine: visible.filter((item) => item.editable),
      catalog: visible.filter((item) => !item.editable),
    }
  }, [scripts, query])

  const readOnly = !script?.editable || !editable
  // Library scripts run as edited (saved or not); catalog scripts run by workflow name.
  const runsSource = Boolean(script?.editable) && editable
  const runnable = script && (runsSource ? Boolean(source.trim()) : script.workflows.length > 0)

  const listItem = (item) => (
    <ListItemButton
      key={item.id}
      selected={item.id === selectedId}
      onClick={() => guard() && onSelect(item.id)}
      dense
    >
      <ListItemText
        primary={item.editable ? item.id : item.id.replace(/^catalog\//, '')}
        secondary={
          item.error
            ? `problem: ${item.error}`
            : item.workflows.map((wf) => `${wf.env}/${wf.name}`).join(', ') || 'no workflows'
        }
        slotProps={{
          primary: { sx: { fontFamily: 'ui-monospace, Menlo, Consolas, monospace', fontSize: 13 } },
          secondary: { sx: { color: item.error ? 'error.main' : undefined }, noWrap: true },
        }}
      />
    </ListItemButton>
  )

  return (
    <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', md: '300px 1fr' } }}>
      <Paper variant="outlined" sx={{ alignSelf: 'start' }}>
        <Box sx={{ p: 1.5, display: 'flex', gap: 1 }}>
          <TextField
            size="small"
            placeholder="Search scripts"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            slotProps={{ htmlInput: { 'aria-label': 'search scripts' } }}
            sx={{ flex: 1 }}
          />
          {editable && (
            <Button
              variant="contained"
              startIcon={<AddIcon />}
              onClick={() => guard() && onSelect('new')}
            >
              New
            </Button>
          )}
        </Box>
        <List dense sx={{ maxHeight: 640, overflow: 'auto', pt: 0 }}>
          {editable && <ListSubheader>My scripts</ListSubheader>}
          {editable && groups.mine.map(listItem)}
          {editable && scripts && groups.mine.length === 0 && (
            <Typography variant="body2" color="text.secondary" sx={{ px: 2, pb: 1 }}>
              None yet: start one with New.
            </Typography>
          )}
          <ListSubheader>Catalog (read-only)</ListSubheader>
          {groups.catalog.map(listItem)}
        </List>
      </Paper>

      {script ? (
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Stack direction="row" spacing={1} sx={{ mb: 2, flexWrap: 'wrap', alignItems: 'center', rowGap: 1 }}>
            <TextField
              size="small"
              label="Script name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              disabled={!script.isNew}
              error={script.isNew && name !== '' && !NAME.test(name)}
              helperText={script.isNew ? 'lowercase, digits, - and _' : ' '}
              sx={{ width: 240 }}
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
              helperText=" "
              sx={{ width: 200 }}
            >
              {Object.entries(FORMATS).map(([value, label]) => (
                <MenuItem key={value} value={value}>
                  {label}
                </MenuItem>
              ))}
            </TextField>
            <Box sx={{ flex: 1 }} />
            {!script.editable && <Chip label="read-only catalog script" size="small" sx={{ mb: 2.5 }} />}
            {dirty && <Chip label="unsaved" color="warning" size="small" sx={{ mb: 2.5 }} />}
          </Stack>

          <CodeEditor
            ref={editor}
            value={source}
            onChange={setSource}
            readOnly={readOnly}
            errorLine={check?.error ? check.line : null}
          />

          <Box sx={{ mt: 1.5 }}>
            <Problems check={check} onGoto={(line, column) => editor.current?.focusLine(line, column)} />
          </Box>

          <Stack direction="row" spacing={1} sx={{ mt: 2, flexWrap: 'wrap', rowGap: 1 }}>
            {!readOnly && (
              <Button variant="contained" startIcon={<SaveIcon />} disabled={busy || (!dirty && !script.isNew)} onClick={save}>
                Save
              </Button>
            )}
            <Button
              variant="contained"
              color="secondary"
              startIcon={<PlayArrowIcon />}
              disabled={busy || !runnable || Boolean(check?.error)}
              onClick={() => setRunning(true)}
            >
              Run
            </Button>
            <Button
              startIcon={<RuleIcon />}
              onClick={async () => {
                try {
                  const result = await validateScript({ format, source, name: NAME.test(name) ? name : 'script' })
                  setCheck({ workflows: result.workflows })
                } catch (error) {
                  setCheck({ error: error.message, line: error.details?.line, column: error.details?.column })
                }
              }}
            >
              Validate
            </Button>
            <Button startIcon={<MenuBookIcon />} onClick={() => setShowReference(true)}>
              Reference
            </Button>
            {editable && !script.isNew && (
              <Button startIcon={<ContentCopyIcon />} onClick={duplicate}>
                Duplicate
              </Button>
            )}
            <Box sx={{ flex: 1 }} />
            {!readOnly && !script.isNew && (
              <Button color="error" startIcon={<DeleteIcon />} disabled={busy} onClick={() => setConfirmDelete(true)}>
                Delete
              </Button>
            )}
          </Stack>
          {!editable && (
            <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 1 }}>
              This service is read-only: set NAUTO_SCRIPTS_DIR to create and edit scripts here.
            </Typography>
          )}
        </Paper>
      ) : (
        <Paper variant="outlined" sx={{ p: 4, color: 'text.secondary' }}>
          <Typography variant="h6" gutterBottom>
            Scripts
          </Typography>
          <Typography variant="body2">
            Pick a script on the left to read or run it
            {editable ? ', or start a new one. Scripts are Python-like by default; see the Reference for every action.' : '.'}
          </Typography>
        </Paper>
      )}

      <Drawer anchor="right" open={showReference} onClose={() => setShowReference(false)}>
        <Box sx={{ width: { xs: 340, sm: 460 }, p: 2 }} role="region" aria-label="action reference">
          <Typography variant="h6" gutterBottom>
            Reference
          </Typography>
          <ActionReference
            reference={reference}
            onInsert={
              !readOnly && format === 'dsl'
                ? (text) => {
                    editor.current?.insert(`${text}\n`, text.indexOf('(') + 1 + (text.includes('""') ? 1 : 0))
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
          workflows={script.workflows}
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
          <Typography variant="body2">
            The script file is removed from the library and its workflows from the catalog.
            Running tasks are not affected. This cannot be undone.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmDelete(false)}>Cancel</Button>
          <Button color="error" variant="contained" onClick={remove}>
            Delete
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}
