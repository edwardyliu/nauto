import { useEffect, useMemo, useRef, useState } from 'react'
import Box from '@mui/material/Box'
import FormControl from '@mui/material/FormControl'
import FormControlLabel from '@mui/material/FormControlLabel'
import InputLabel from '@mui/material/InputLabel'
import MenuItem from '@mui/material/MenuItem'
import Paper from '@mui/material/Paper'
import Select from '@mui/material/Select'
import Switch from '@mui/material/Switch'
import Typography from '@mui/material/Typography'

import { formatBytes, formatClock, formatDuration } from '../status.js'

const LEVELS = ['debug', 'info', 'warning', 'error']
const COLORS = {
  debug: 'text.secondary',
  info: 'text.primary',
  warning: 'warning.main',
  error: 'error.main',
  passed: 'success.main',
  failed: 'error.main',
  ignored: 'text.secondary',
}

// One readable line per event: [time, job, tag, text, color].
export function describe(event) {
  switch (event.kind) {
    case 'job_started':
      return ['▶', `job started${event.attempt > 1 ? ` (attempt ${event.attempt})` : ''}`, 'info']
    case 'workflow_started':
      return ['→', `workflow ${event.workflow} (${event.steps} steps)`, 'info']
    case 'step_finished': {
      const mark = event.status === 'passed' ? '✓' : event.status === 'failed' ? '✗' : '–'
      const label = event.label ? ` "${event.label}"` : ''
      const tail = event.error ? ` — ${event.error}` : ` · ${formatDuration(event.duration_ms / 1000)}`
      return [mark, `step ${event.step + 1} ${event.action}${label}${tail}`, event.status]
    }
    case 'log':
      return [event.level, event.message, event.level]
    case 'artifact':
      return ['+', `saved ${event.type} ${event.name} (${formatBytes(event.size)})`, 'info']
    case 'job_finished':
      return [
        '■',
        `job ${event.status} in ${formatDuration(event.duration_ms / 1000)}${event.error ? ` — ${event.error}` : ''}`,
        event.status === 'passed' ? 'passed' : event.status === 'failed' ? 'failed' : 'info',
      ]
    default:
      return ['', JSON.stringify(event), 'debug']
  }
}

function levelOf(event) {
  if (event.kind === 'log') return event.level
  if (event.kind === 'step_finished') return event.status === 'failed' ? 'error' : 'debug'
  if (event.kind === 'job_finished') return event.status === 'passed' ? 'info' : 'error'
  return 'info'
}

export default function LogViewer({ events, jobs, jobFilter, setJobFilter, truncated }) {
  const [minLevel, setMinLevel] = useState('debug')
  const [showSteps, setShowSteps] = useState(true)
  const box = useRef(null)
  const stick = useRef(true)

  const names = useMemo(() => Object.fromEntries(jobs.map((job) => [job.id, job.name])), [jobs])
  const visible = useMemo(() => {
    const threshold = LEVELS.indexOf(minLevel)
    return events.filter((event) => {
      if (jobFilter !== 'all' && event.job_id !== jobFilter && event.job_id !== '') return false
      if (!showSteps && (event.kind === 'step_finished' || event.kind === 'workflow_started')) {
        return false
      }
      return LEVELS.indexOf(levelOf(event)) >= threshold
    })
  }, [events, jobFilter, minLevel, showSteps])

  useEffect(() => {
    const element = box.current
    if (element && stick.current) element.scrollTop = element.scrollHeight
  }, [visible.length])

  return (
    <Paper variant="outlined" sx={{ p: 1.5 }}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 2, mb: 1 }}>
        <Typography variant="subtitle2" sx={{ flex: 1 }}>
          Logs
        </Typography>
        <FormControl size="small" sx={{ minWidth: 180 }}>
          <InputLabel id="log-job">Job</InputLabel>
          <Select
            labelId="log-job"
            label="Job"
            value={jobFilter}
            onChange={(event) => setJobFilter(event.target.value)}
          >
            <MenuItem value="all">All jobs</MenuItem>
            {jobs.map((job) => (
              <MenuItem key={job.id} value={job.id}>
                {job.name}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <FormControl size="small" sx={{ minWidth: 130 }}>
          <InputLabel id="log-level">Level</InputLabel>
          <Select
            labelId="log-level"
            label="Level"
            value={minLevel}
            onChange={(event) => setMinLevel(event.target.value)}
          >
            {LEVELS.map((level) => (
              <MenuItem key={level} value={level}>
                {level} and up
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <FormControlLabel
          control={<Switch size="small" checked={showSteps} onChange={(e) => setShowSteps(e.target.checked)} />}
          label="Steps"
        />
      </Box>
      <Box
        ref={box}
        role="log"
        aria-label="task log"
        onScroll={(event) => {
          const element = event.currentTarget
          stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 24
        }}
        sx={{
          fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
          fontSize: 13,
          lineHeight: 1.6,
          bgcolor: 'grey.50',
          border: 1,
          borderColor: 'divider',
          borderRadius: 1,
          p: 1,
          height: 360,
          overflow: 'auto',
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
        }}
      >
        {truncated && (
          <Box sx={{ color: 'text.secondary' }}>… older events were trimmed by the server</Box>
        )}
        {visible.map((event) => {
          const [tag, text, tone] = describe(event)
          const who = event.job_id ? names[event.job_id] || event.job : 'worker'
          return (
            <Box key={event.id} data-kind={event.kind} sx={{ color: COLORS[tone] ?? 'text.primary' }}>
              <Box component="span" sx={{ color: 'text.secondary' }}>
                {formatClock(event.ts)}{' '}
              </Box>
              {jobFilter === 'all' && (
                <Box component="span" sx={{ color: 'primary.main' }}>
                  {who}{' '}
                </Box>
              )}
              <Box component="span" sx={{ fontWeight: 600 }}>
                {tag}
              </Box>{' '}
              {text}
            </Box>
          )
        })}
        {visible.length === 0 && <Box sx={{ color: 'text.secondary' }}>No log lines yet.</Box>}
      </Box>
    </Paper>
  )
}
