import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ArrowBackRounded from '@mui/icons-material/ArrowBackRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import FileDownloadRounded from '@mui/icons-material/FileDownloadRounded'
import ScheduleRounded from '@mui/icons-material/ScheduleRounded'
import TaskAltRounded from '@mui/icons-material/TaskAltRounded'
import TimerOutlined from '@mui/icons-material/TimerOutlined'
import WorkspacesRounded from '@mui/icons-material/WorkspacesRounded'
import Alert from '@mui/material/Alert'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import ButtonBase from '@mui/material/ButtonBase'
import IconButton from '@mui/material/IconButton'
import LinearProgress from '@mui/material/LinearProgress'
import Paper from '@mui/material/Paper'
import Skeleton from '@mui/material/Skeleton'
import Table from '@mui/material/Table'
import TableBody from '@mui/material/TableBody'
import TableCell from '@mui/material/TableCell'
import TableContainer from '@mui/material/TableContainer'
import TableHead from '@mui/material/TableHead'
import TableRow from '@mui/material/TableRow'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'

import { cancelTask, fetchEvents, fetchTask } from '../api.js'
import { usePolling, useNow } from '../hooks.js'
import { exportResults } from '../rows.js'
import { elapsed, formatDateTime, formatDuration, formatRelative, isActive } from '../status.js'
import { MONO, paletteColor } from '../theme.jsx'
import LiveView from './LiveView.jsx'
import LogViewer from './LogViewer.jsx'
import OutcomeBar from './OutcomeBar.jsx'
import StatusChip from './StatusChip.jsx'

const MAX_EVENTS = 5000
const KINDS = { python: 'Python', workflow: 'Workflows' }

function Meta({ icon: Icon, children, title }) {
  return (
    <Box
      component="span"
      title={title}
      sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, color: 'text.secondary', fontSize: 14 }}
    >
      <Icon sx={{ fontSize: 17 }} />
      {children}
    </Box>
  )
}

function CopyId({ id }) {
  const [copied, setCopied] = useState(false)
  return (
    <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, color: 'text.secondary' }}>
      <Box component="span" sx={{ fontFamily: MONO, fontSize: 13 }}>
        {id}
      </Box>
      <Tooltip title={copied ? 'Copied' : 'Copy task id'}>
        <IconButton
          size="small"
          aria-label="copy task id"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(id)
              setCopied(true)
              setTimeout(() => setCopied(false), 1500)
            } catch {
              setCopied(false)
            }
          }}
        >
          <ContentCopyRounded sx={{ fontSize: 15 }} />
        </IconButton>
      </Tooltip>
    </Box>
  )
}

function JobsList({ jobs, selected, onSelect, now }) {
  return (
    <Paper variant="outlined" sx={{ p: 2, borderRadius: '14px', minWidth: 0 }}>
      <Typography variant="subtitle2" sx={{ mb: 1.5 }}>
        Jobs{' '}
        <Typography component="span" variant="caption" color="text.secondary">
          {jobs.length}
        </Typography>
      </Typography>
      <Box role="list" aria-label="jobs" sx={{ display: 'grid', gap: 1, maxHeight: 470, overflow: 'auto', pr: 0.5 }}>
        {jobs.map((job) => {
          const isSelected = job.id === selected
          const tone = job.status === 'failed' ? 'status.failed' : job.status === 'passed' ? 'status.passed' : 'status.running'
          return (
            <ButtonBase
              key={job.id}
              role="listitem"
              onClick={() => onSelect(job.id)}
              data-testid={`job-${job.id}`}
              aria-current={isSelected ? 'true' : undefined}
              sx={(theme) => ({
                display: 'block',
                textAlign: 'left',
                width: '100%',
                p: 1.5,
                borderRadius: '10px',
                border: 1,
                borderColor: isSelected ? theme.alpha(theme.vars.palette.primary.main, 0.6) : 'divider',
                bgcolor: isSelected ? theme.alpha(theme.vars.palette.primary.main, 0.06) : 'transparent',
                transition: 'background-color 120ms, border-color 120ms',
                '&:hover': { bgcolor: isSelected ? undefined : theme.vars.palette.surface.hover },
              })}
            >
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                <Typography variant="body2" sx={{ fontWeight: 600, flex: 1, minWidth: 0 }} noWrap title={job.name}>
                  {job.name}
                </Typography>
                <StatusChip status={job.status} />
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mt: 1 }}>
                <LinearProgress
                  variant={!job.steps_total && job.status === 'running' ? 'indeterminate' : 'determinate'}
                  value={progress(job)}
                  sx={(theme) => ({
                    flex: 1,
                    height: 4,
                    bgcolor: theme.vars.palette.surface.ring,
                    '& .MuiLinearProgress-bar': { bgcolor: paletteColor(theme, tone) },
                  })}
                />
                <Typography variant="caption" color="text.secondary" sx={{ fontVariantNumeric: 'tabular-nums' }}>
                  {job.steps_total ? `${job.steps_done}/${job.steps_total}` : job.steps_done} steps ·{' '}
                  {formatDuration(elapsed(job, now))}
                </Typography>
              </Box>
              {job.status === 'running' && job.step && (
                <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.75 }} noWrap>
                  {job.step.action}
                  {job.step.label ? ` — ${job.step.label}` : ''}
                </Typography>
              )}
              {job.error && job.status !== 'running' && (
                <Typography
                  variant="caption"
                  component="div"
                  sx={(theme) => ({ mt: 0.75, color: paletteColor(theme, 'status.failed'), overflowWrap: 'anywhere' })}
                >
                  {job.error}
                </Typography>
              )}
            </ButtonBase>
          )
        })}
      </Box>
    </Paper>
  )
}

// Python jobs have no step count in advance: full once done, empty while queued.
function progress(job) {
  if (job.steps_total) return Math.min(100, (100 * job.steps_done) / job.steps_total)
  return isActive(job.status) ? 0 : 100
}

function preview(value) {
  if (value === undefined || value === null) return ''
  const text = JSON.stringify(value)
  return text.length > 300 ? `${text.slice(0, 299)}…` : text
}

function Results({ task }) {
  const rows = task.result?.rows ?? []
  if (rows.length === 0) return null
  const python = task.result?.kind === 'python'
  return (
    <Paper variant="outlined" sx={{ borderRadius: '14px', overflow: 'hidden' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', px: 2, py: 1.25 }}>
        <Typography variant="subtitle2" sx={{ flex: 1 }}>
          Results · {task.result.passed} passed, {task.result.failed} failed
          {task.result.skipped ? `, ${task.result.skipped} skipped` : ''}
        </Typography>
        <Tooltip title="Download results as CSV">
          <IconButton aria-label="download results" onClick={() => exportResults(rows, `nauto-${task.id}.csv`)}>
            <FileDownloadRounded />
          </IconButton>
        </Tooltip>
      </Box>
      <TableContainer sx={{ maxHeight: 380 }}>
        <Table size="small" stickyHeader aria-label="results">
          <TableHead>
            <TableRow>
              <TableCell>Job</TableCell>
              <TableCell>Browser</TableCell>
              <TableCell>Status</TableCell>
              {python && <TableCell>Returned</TableCell>}
              <TableCell>Error</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row, index) => (
              <TableRow key={row.job ?? index} hover>
                <TableCell sx={{ fontWeight: 500 }}>{row.name}</TableCell>
                <TableCell sx={{ fontFamily: MONO, fontSize: 12.5 }}>{row.browser}</TableCell>
                <TableCell>
                  <StatusChip status={row.status} />
                </TableCell>
                {python && (
                  <TableCell
                    title={preview(row.value)}
                    sx={{ fontFamily: MONO, fontSize: 12.5, maxWidth: 460, overflowWrap: 'anywhere' }}
                  >
                    {preview(row.value)}
                  </TableCell>
                )}
                <TableCell
                  sx={(theme) => ({ color: paletteColor(theme, 'status.failed'), maxWidth: 420, overflowWrap: 'anywhere' })}
                >
                  {row.error}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  )
}

function Loading() {
  return (
    <Box aria-label="loading task" sx={{ display: 'grid', gap: 2 }}>
      <Skeleton variant="rounded" height={120} />
      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', md: '5fr 7fr' } }}>
        <Skeleton variant="rounded" height={320} />
        <Skeleton variant="rounded" height={320} />
      </Box>
    </Box>
  )
}

export default function TaskDetail({ taskId, onBack, onNotice }) {
  const [task, setTask] = useState(null)
  const [missing, setMissing] = useState(false)
  const [events, setEvents] = useState([])
  const [truncated, setTruncated] = useState(false)
  const [selectedJob, setSelectedJob] = useState(null)
  const [jobFilter, setJobFilter] = useState('all')
  const cursor = useRef('0')
  const received = useRef(new Set())
  const drained = useRef(false)

  useEffect(() => {
    setTask(null)
    setMissing(false)
    setEvents([])
    setTruncated(false)
    setSelectedJob(null)
    setJobFilter('all')
    cursor.current = '0'
    received.current = new Set()
    drained.current = false
  }, [taskId])

  const active = task ? isActive(task.status) : true
  const now = useNow(active)

  const loadTask = useCallback(async () => {
    try {
      setTask(await fetchTask(taskId))
    } catch (error) {
      if (error.status === 404) setMissing(true)
      else onNotice?.({ severity: 'error', message: error.message })
    }
  }, [taskId, onNotice])

  const loadEvents = useCallback(async () => {
    let more = true
    while (more) {
      const page = await fetchEvents(taskId, cursor.current)
      more = page.events.length >= 500
      if (page.events.length === 0) break
      cursor.current = page.next
      // Polls can overlap (the final fetch, React's dev double-mount): skip repeats.
      const fresh = page.events.filter((event) => !received.current.has(event.id))
      fresh.forEach((event) => received.current.add(event.id))
      if (fresh.length === 0) continue
      setEvents((current) => {
        const next = current.concat(fresh)
        if (next.length > MAX_EVENTS) {
          setTruncated(true)
          return next.slice(next.length - MAX_EVENTS)
        }
        return next
      })
    }
  }, [taskId])

  usePolling(loadTask, 1000, !missing && active)
  usePolling(loadEvents, 1000, !missing && active)

  // When the task ends, fetch whatever was logged after the last poll.
  useEffect(() => {
    if (task && !active && !drained.current) {
      drained.current = true
      loadEvents().catch(() => {})
    }
  }, [task, active, loadEvents])

  const jobs = useMemo(() => task?.jobs ?? [], [task])
  useEffect(() => {
    if (jobs.length === 0) return
    const current = jobs.find((job) => job.id === selectedJob)
    if (!current) {
      const running = jobs.find((job) => job.status === 'running')
      setSelectedJob((running ?? jobs[0]).id)
    }
  }, [jobs, selectedJob])

  const back = (
    <Button startIcon={<ArrowBackRounded />} onClick={onBack} size="small" sx={{ mb: 1.5, ml: -1 }}>
      All runs
    </Button>
  )

  if (missing) {
    return (
      <Box>
        {back}
        <Alert severity="warning">This run does not exist or has expired.</Alert>
      </Box>
    )
  }
  if (!task) {
    return (
      <Box>
        {back}
        <Loading />
      </Box>
    )
  }

  const job = jobs.find((item) => item.id === selectedJob) ?? null
  const done = task.jobs_done || 0
  const total = task.jobs_total || jobs.length
  return (
    <Box>
      {back}
      <Box sx={{ display: 'grid', gap: 2 }}>
        <Paper variant="outlined" sx={{ p: { xs: 2, sm: 2.5 }, borderRadius: '14px' }}>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5 }}>
            <Typography variant="h5" component="h1" sx={{ flex: '1 1 260px', minWidth: 0, overflowWrap: 'anywhere' }}>
              {task.title || task.id}
            </Typography>
            <StatusChip status={task.status} size="medium" />
            {active && (
              <Button
                variant="outlined"
                color="error"
                size="small"
                onClick={async () => {
                  try {
                    await cancelTask(task.id)
                    onNotice({ severity: 'info', message: 'Cancelling the run…' })
                  } catch (error) {
                    onNotice({ severity: 'error', message: error.message })
                  }
                }}
              >
                Cancel run
              </Button>
            )}
          </Box>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 2.5, rowGap: 1, mt: 1.5 }}>
            <Meta icon={WorkspacesRounded}>
              {KINDS[task.kind] ?? task.kind ?? 'Run'}
              {task.browsers?.length ? ` · ${task.browsers.join(', ')}` : ''}
            </Meta>
            <Meta icon={ScheduleRounded} title={formatDateTime(task.created)}>
              Queued {formatRelative(task.created, now)}
            </Meta>
            <Meta icon={TimerOutlined}>
              {task.started ? `Ran ${formatDuration(elapsed(task, now))}` : 'Not started'}
            </Meta>
            <Meta icon={TaskAltRounded}>
              {done}/{total} jobs done
              {task.jobs_passed ? ` · ${task.jobs_passed} passed` : ''}
              {task.jobs_failed ? ` · ${task.jobs_failed} failed` : ''}
            </Meta>
            <CopyId id={task.id} />
          </Box>
          <OutcomeBar total={total} passed={task.jobs_passed || 0} failed={task.jobs_failed || 0} active={active} />
        </Paper>
        {task.status === 'error' && <Alert severity="warning">{task.error || 'The run did not finish.'}</Alert>}
        <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', md: 'minmax(0, 5fr) minmax(0, 7fr)' } }}>
          <JobsList
            jobs={jobs}
            selected={selectedJob}
            now={now}
            onSelect={(id) => {
              setSelectedJob(id)
              if (jobFilter !== 'all') setJobFilter(id)
            }}
          />
          <LiveView taskId={task.id} job={job} />
        </Box>
        <LogViewer
          events={events}
          jobs={jobs}
          jobFilter={jobFilter}
          setJobFilter={setJobFilter}
          truncated={truncated}
        />
        <Results task={task} />
      </Box>
    </Box>
  )
}
