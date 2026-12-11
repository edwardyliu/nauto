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

import { runDirect } from '../api.js'
import { parseDataRows } from '../rows.js'
import { MONO } from '../theme.jsx'

const CODE = { fontFamily: MONO, fontSize: 13 }

// Queue a direct run: a catalog workflow (pick one of `workflows`) or the editor's
// script (`script`), once or once per data row, with optional variables.
export default function RunDialog({ open, onClose, title, script, workflows = [], email, onQueued }) {
  const [workflow, setWorkflow] = useState('')
  const [variables, setVariables] = useState('')
  const [rows, setRows] = useState('')
  const [receipt, setReceipt] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const chosen = workflow || (workflows[0] ? `${workflows[0].env}/${workflows[0].name}` : '')

  const submit = async () => {
    setError(null)
    let data
    try {
      data = parseDataRows(rows)
    } catch (problem) {
      setError(problem.message)
      return
    }
    const body = { variables }
    if (script) {
      body.script = script
    } else {
      const [env, ...name] = chosen.split('/')
      body.workflow = { env, name: name.join('/') }
    }
    if (data.length > 0) body.rows = data
    if (receipt.trim()) body.receipt = receipt.trim()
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
          {!script && workflows.length > 1 && (
            <TextField
              select
              label="Workflow"
              value={chosen}
              onChange={(event) => setWorkflow(event.target.value)}
            >
              {workflows.map((item) => (
                <MenuItem key={`${item.env}/${item.name}`} value={`${item.env}/${item.name}`}>
                  {item.env}/{item.name}
                </MenuItem>
              ))}
            </TextField>
          )}
          <TextField
            label="Variables"
            placeholder={'base_url=https://staging.example.com\nuser=ada'}
            helperText="One name=value per line; scripts read them as ${name}."
            multiline
            minRows={3}
            value={variables}
            onChange={(event) => setVariables(event.target.value)}
            slotProps={{ htmlInput: { style: CODE } }}
          />
          <TextField
            label="Data rows (optional CSV)"
            placeholder={'user,password_hint\nada,first\ngrace,second'}
            helperText="A header line, then one line per row: each row runs as its own parallel job."
            multiline
            minRows={3}
            value={rows}
            onChange={(event) => setRows(event.target.value)}
            slotProps={{ htmlInput: { style: CODE } }}
          />
          {email && (
            <TextField
              label="Email report to (optional)"
              type="email"
              value={receipt}
              onChange={(event) => setReceipt(event.target.value)}
            />
          )}
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2.5 }}>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="contained"
          endIcon={<PlayArrowRounded />}
          disabled={busy || (!script && !chosen)}
          onClick={submit}
        >
          Run
        </Button>
      </DialogActions>
    </Dialog>
  )
}
