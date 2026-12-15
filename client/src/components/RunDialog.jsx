import { useState } from 'react'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import Alert from '@mui/material/Alert'
import Button from '@mui/material/Button'
import Dialog from '@mui/material/Dialog'
import DialogActions from '@mui/material/DialogActions'
import DialogContent from '@mui/material/DialogContent'
import DialogTitle from '@mui/material/DialogTitle'
import MenuItem from '@mui/material/MenuItem'
import Stack from '@mui/material/Stack'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'

import { runDirect } from '../api.js'
import { parseDataRows } from '../rows.js'
import { MONO } from '../theme.jsx'

const CODE = { fontFamily: MONO, fontSize: 13 }
const ALL = '*'

// Queue a run, once or once per data row, in one or more browsers:
// - a Python script's task (`tasks` given): the editor's source (`script`) or a saved
//   script (`scriptId`), with one field per task input;
// - otherwise the editor's JSON/XML/CSV document (`script`), or a saved document's
//   workflows (`scriptId`; pick one of `workflows` or run them all), with variables.
export default function RunDialog({
  open,
  onClose,
  title,
  script,
  scriptId = null,
  workflows = [],
  tasks = null,
  defaultBrowser = 'chromium',
  onQueued,
}) {
  const python = Array.isArray(tasks)
  const [workflow, setWorkflow] = useState('')
  const [taskName, setTaskName] = useState('')
  const [inputs, setInputs] = useState({})
  const [variables, setVariables] = useState('')
  const [rows, setRows] = useState('')
  const [browsers, setBrowsers] = useState(defaultBrowser)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const chosen = workflow || ALL
  const task = python ? (tasks.find((item) => item.name === taskName) ?? tasks[0] ?? null) : null

  const submit = async () => {
    setError(null)
    let data
    try {
      data = parseDataRows(rows)
    } catch (problem) {
      setError(problem.message)
      return
    }
    const body = {
      rows: data,
      browsers: browsers
        .split(',')
        .map((name) => name.trim())
        .filter(Boolean),
    }
    if (python) {
      Object.assign(body, script ? { python: true, source: script.source, name: script.name } : { python: true, scriptId })
      body.task = task.name
      body.inputs = Object.fromEntries(
        task.params
          .map((param) => [param.name, inputs[param.name] ?? ''])
          .filter(([, value]) => value !== ''),
      )
    } else {
      body.inputs = variables
      if (script) Object.assign(body, { format: script.format, source: script.source })
      else Object.assign(body, { scriptId, workflow: chosen === ALL ? null : chosen })
    }
    setBusy(true)
    try {
      const taskId = await runDirect(body)
      onQueued(taskId)
    } catch (problem) {
      setError(problem.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Run {title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {python && tasks.length > 1 && (
            <TextField
              select
              label="Task"
              value={task?.name ?? ''}
              onChange={(event) => {
                setTaskName(event.target.value)
                setInputs({})
              }}
            >
              {tasks.map((item) => (
                <MenuItem key={item.name} value={item.name}>
                  {item.name}
                </MenuItem>
              ))}
            </TextField>
          )}
          {python && task?.description && (
            <Typography variant="body2" color="text.secondary">
              {task.description}
            </Typography>
          )}
          {python &&
            task?.params.map((param) => (
              <TextField
                key={param.name}
                label={`${param.name}${param.annotation ? `: ${param.annotation}` : ''}`}
                required={param.required}
                placeholder={param.required ? '' : `default: ${param.default}`}
                helperText={param.required ? 'Required, unless every data row sets it.' : undefined}
                value={inputs[param.name] ?? ''}
                onChange={(event) => setInputs({ ...inputs, [param.name]: event.target.value })}
                slotProps={{ htmlInput: { style: CODE } }}
              />
            ))}
          {!python && !script && workflows.length > 1 && (
            <TextField
              select
              label="Workflow"
              value={chosen}
              onChange={(event) => setWorkflow(event.target.value)}
            >
              <MenuItem value={ALL}>All {workflows.length} workflows</MenuItem>
              {workflows.map((item) => (
                <MenuItem key={item.name} value={item.name}>
                  {item.name}
                </MenuItem>
              ))}
            </TextField>
          )}
          {!python && (
            <TextField
              label="Variables"
              placeholder={'base_url=https://staging.example.com\nuser=ada'}
              helperText="One name=value per line; workflows read them as ${name}."
              multiline
              minRows={3}
              value={variables}
              onChange={(event) => setVariables(event.target.value)}
              slotProps={{ htmlInput: { style: CODE } }}
            />
          )}
          <TextField
            label="Data rows (optional CSV)"
            placeholder={python ? 'sku,qty\nA1,2\nB2,1' : 'user,password_hint\nada,first\ngrace,second'}
            helperText={
              python
                ? 'A header line with input names, then one line per row: each row runs as its own parallel job and overrides the fields above.'
                : 'A header line, then one line per row: each row runs as its own parallel job.'
            }
            multiline
            minRows={3}
            value={rows}
            onChange={(event) => setRows(event.target.value)}
            slotProps={{ htmlInput: { style: CODE } }}
          />
          <TextField
            label="Browsers"
            helperText="Comma-separated, e.g. chromium, firefox, webkit: everything runs in each of them."
            value={browsers}
            onChange={(event) => setBrowsers(event.target.value)}
            slotProps={{ htmlInput: { style: CODE } }}
          />
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2.5 }}>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="contained"
          endIcon={<PlayArrowRounded />}
          disabled={busy || (python ? !task : !script && !scriptId) || !browsers.trim()}
          onClick={submit}
        >
          Run
        </Button>
      </DialogActions>
    </Dialog>
  )
}
