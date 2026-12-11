import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ArrowBackIcon from '@mui/icons-material/ArrowBack'
import FileDownloadIcon from '@mui/icons-material/FileDownload'
import Alert from '@mui/material/Alert'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import IconButton from '@mui/material/IconButton'
import LinearProgress from '@mui/material/LinearProgress'
import Paper from '@mui/material/Paper'
import Table from '@mui/material/Table'
import TableBody from '@mui/material/TableBody'
import TableCell from '@mui/material/TableCell'
import TableContainer from '@mui/material/TableContainer'
import TableHead from '@mui/material/TableHead'
import TableRow from '@mui/material/TableRow'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'

import { fetchEvents, fetchTask } from '../api.js'
import { usePolling, useNow } from '../hooks.js'
import { exportResults } from '../rows.js'
import { elapsed, formatDateTime, formatDuration, isActive } from '../status.js'
import LiveView from './LiveView.jsx'
import LogViewer from './LogViewer.jsx'
import StatusChip from './StatusChip.jsx'

const MAX_EVENTS = 5000

function JobsTable({ jobs, selected, onSelect, now }) {
  return (
    <Paper variant="outlined">
      <TableContainer sx={{ maxHeight: 420 }}>
        <Table size="small" stickyHeader aria-label="jobs">
          <TableHead>
            <TableRow>
              <TableCell>Job</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Progress</TableCell>
              <TableCell>Time</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {jobs.map((job) => (
              <TableRow
                key={job.id}
                hover
                selected={job.id === selected}
                onClick={() => onSelect(job.id)}
                sx={{ cursor: 'pointer' }}
                data-testid={`job-${job.id}`}
              >
                <TableCell>
                  <Typography variant="body2" sx={{ fontWeight: 500 }}>
                    {job.name}
                  </Typography>
                  {job.status === 'running' && job.step && (
                    <Typography variant="caption" color="text.secondary" component="div">
                      {job.step.action}
                      {job.step.label ? ` — ${job.step.label}` : ''}
                    </Typography>
                  )}
                  {job.error && job.status !== 'running' && (
                    <Typography variant="caption" color="error.main" component="div">
                      {job.error}
                    </Typography>
                  )}
                </TableCell>
                <TableCell>
                  <StatusChip status={job.status} />
                </TableCell>
                <TableCell sx={{ minWidth: 110 }}>
                  <Typography variant="caption">
                    {job.steps_done}/{job.steps_total || '?'} steps
                  </Typography>
                  <LinearProgress
                    variant="determinate"
                    color={job.status === 'failed' ? 'error' : 'primary'}
                    value={job.steps_total ? Math.min(100, (100 * job.steps_done) / job.steps_total) : 0}
                  />
                </TableCell>
                <TableCell>{formatDuration(elapsed(job, now))}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  )
}

function Results({ task }) {
  const rows = task.result?.rows ?? []
  if (rows.length === 0) return null
  // Order lookups report "id, memos" as their last log line; other tasks just log.
  const outputLabel = task.kind === 'scan' ? 'Order' : 'Last output'
  return (
    <Paper variant="outlined">
      <Box sx={{ display: 'flex', alignItems: 'center', px: 2, pt: 1 }}>
        <Typography variant="subtitle2" sx={{ flex: 1 }}>
          Results · {task.result.passed} passed, {task.result.failed} failed
          {task.emailed ? ' · report emailed' : ''}
        </Typography>
        <Tooltip title="Download results as CSV">
          <IconButton aria-label="download results" onClick={() => exportResults(rows, `nauto-${task.id}.csv`)}>
            <FileDownloadIcon />
          </IconButton>
        </Tooltip>
      </Box>
      <TableContainer sx={{ maxHeight: 360 }}>
        <Table size="small" stickyHeader aria-label="results">
          <TableHead>
            <TableRow>
              <TableCell>User / job</TableCell>
              <TableCell>Workflow</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>{outputLabel}</TableCell>
              <TableCell>Error</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row, index) => (
              <TableRow key={index}>
                <TableCell>{row.usrId}</TableCell>
                <TableCell>
                  {row.env}/{row.name}
                </TableCell>
                <TableCell>
                  <StatusChip status={row.status} />
                </TableCell>
                <TableCell>{[row.orderId, row.memos].filter(Boolean).join(', ')}</TableCell>
                <TableCell sx={{ color: 'error.main', maxWidth: 420 }}>{row.error}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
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
  const drained = useRef(false)

  useEffect(() => {
    setTask(null)
    setMissing(false)
    setEvents([])
    setTruncated(false)
    setSelectedJob(null)
    setJobFilter('all')
    cursor.current = '0'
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
      setEvents((current) => {
        const next = current.concat(page.events)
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

  if (missing) {
    return (
      <Box>
        <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ mb: 2 }}>
          All tasks
        </Button>
        <Alert severity="warning">This task does not exist or has expired.</Alert>
      </Box>
    )
  }
  if (!task) return <LinearProgress aria-label="loading task" />

  const job = jobs.find((item) => item.id === selectedJob) ?? null
  const done = task.jobs_done || 0
  const total = task.jobs_total || jobs.length
  return (
    <Box sx={{ display: 'grid', gap: 2 }}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5 }}>
        <Button startIcon={<ArrowBackIcon />} onClick={onBack}>
          All tasks
        </Button>
        <Typography variant="h6" sx={{ flex: 1, minWidth: 200 }}>
          {task.title || task.id}
        </Typography>
        <StatusChip status={task.status} size="medium" />
      </Box>
      <Typography variant="body2" color="text.secondary">
        {task.kind ? `${task.kind} · ` : ''}queued {formatDateTime(task.created)} · ran{' '}
        {formatDuration(elapsed(task, now))} · {done}/{total} jobs done
        {task.jobs_passed ? ` · ${task.jobs_passed} passed` : ''}
        {task.jobs_failed ? ` · ${task.jobs_failed} failed` : ''} · id {task.id}
      </Typography>
      {active && (
        <LinearProgress
          variant={total && task.status === 'running' ? 'determinate' : 'indeterminate'}
          value={total ? (100 * done) / total : 0}
        />
      )}
      {task.status === 'error' && <Alert severity="warning">{task.error || 'The task did not finish.'}</Alert>}
      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', md: '5fr 7fr' } }}>
        <JobsTable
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
  )
}
