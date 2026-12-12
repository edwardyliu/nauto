import { useEffect, useMemo, useRef, useState } from 'react'
import TerminalRounded from '@mui/icons-material/TerminalRounded'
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
import { MONO } from '../theme.jsx'

const LEVELS = ['debug', 'info', 'warning', 'error']
const TAGS = { debug: 'DEBUG', info: 'INFO', warning: 'WARN', error: 'ERROR' }
// Tones on the terminal surface, which is dark in both colour modes.
const TONES = {
  debug: 'terminal.dim',
  info: 'terminal.text',
  warning: '#fbb315',
  error: '#eb6263',
  passed: '#53c556',
  failed: '#eb6263',
  ignored: 'terminal.dim',
  skipped: 'terminal.dim',
}

// One readable line per event: [tag, text, tone].
export function describe(event) {
  switch (event.kind) {
    case 'job_started':
      return ['▶', `job started${event.attempt > 1 ? ` (attempt ${event.attempt})` : ''}`, 'info']
    case 'workflow_started':
      // Python tasks have no step count in advance.
      return [
        '→',
        event.steps == null ? `task ${event.workflow} started` : `workflow ${event.workflow} (${event.steps} steps)`,
        'info',
      ]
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
    <Paper variant="outlined" sx={{ p: 2, borderRadius: '14px' }}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5, mb: 1.5 }}>
        <Typography variant="subtitle2" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mr: 'auto' }}>
          <TerminalRounded fontSize="small" sx={{ color: 'text.secondary' }} />
          Logs
          <Typography component="span" variant="caption" color="text.secondary">
            {visible.length} line{visible.length === 1 ? '' : 's'}
          </Typography>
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
        <FormControl size="small" sx={{ minWidth: 150 }}>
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
          sx={{ mr: 0 }}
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
        sx={(theme) => ({
          fontFamily: MONO,
          fontSize: 12.5,
          lineHeight: 1.7,
          color: theme.vars.palette.terminal.text,
          bgcolor: theme.vars.palette.terminal.background,
          borderRadius: '10px',
          px: 2,
          py: 1.5,
          height: 380,
          overflow: 'auto',
          colorScheme: 'dark',
        })}
      >
        {truncated && (
          <Box sx={{ color: 'terminal.dim' }}>… older events were trimmed by the server</Box>
        )}
        {visible.map((event) => {
          const [tag, text, tone] = describe(event)
          const who = event.job_id ? names[event.job_id] || event.job : 'worker'
          const color = TONES[tone] ?? 'terminal.text'
          return (
            <Box key={event.id} data-kind={event.kind} sx={{ display: 'flex', gap: 1.5, alignItems: 'baseline' }}>
              <Box component="span" sx={{ color: 'terminal.dim', flexShrink: 0 }}>
                {formatClock(event.ts)}
              </Box>
              {jobFilter === 'all' && (
                <Box
                  component="span"
                  title={who}
                  sx={{
                    color: 'terminal.accent',
                    flexShrink: 0,
                    width: '16ch',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {who}
                </Box>
              )}
              <Box component="span" sx={{ color, fontWeight: 700, flexShrink: 0, width: '5ch' }}>
                {event.kind === 'log' ? TAGS[tag] ?? tag : tag}
              </Box>
              <Box
                component="span"
                sx={{
                  flex: 1,
                  minWidth: 0,
                  whiteSpace: 'pre-wrap',
                  overflowWrap: 'anywhere',
                  color: tone === 'failed' || tone === 'error' ? color : 'inherit',
                }}
              >
                {text}
              </Box>
            </Box>
          )
        })}
        {visible.length === 0 && <Box sx={{ color: 'terminal.dim' }}>No log lines yet.</Box>}
      </Box>
    </Paper>
  )
}
