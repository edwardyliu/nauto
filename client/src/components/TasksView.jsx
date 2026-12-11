import { useCallback, useState } from 'react'
import RefreshIcon from '@mui/icons-material/Refresh'
import Alert from '@mui/material/Alert'
import Box from '@mui/material/Box'
import Chip from '@mui/material/Chip'
import IconButton from '@mui/material/IconButton'
import LinearProgress from '@mui/material/LinearProgress'
import Paper from '@mui/material/Paper'
import Table from '@mui/material/Table'
import TableBody from '@mui/material/TableBody'
import TableCell from '@mui/material/TableCell'
import TableContainer from '@mui/material/TableContainer'
import TableHead from '@mui/material/TableHead'
import TableRow from '@mui/material/TableRow'
import Toolbar from '@mui/material/Toolbar'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'

import { fetchWorkers } from '../api.js'
import { useNow, usePolling } from '../hooks.js'
import { elapsed, formatDateTime, formatDuration, isActive } from '../status.js'
import StatusChip from './StatusChip.jsx'
import TaskDetail from './TaskDetail.jsx'

const KINDS = { job: 'users', scan: 'orders', run: 'run' }

export function JobCounts({ task }) {
  const total = task.jobs_total || 0
  const done = task.jobs_done || 0
  return (
    <Box sx={{ minWidth: 140 }}>
      <Typography variant="body2">
        {done}/{total} done
        {task.jobs_failed ? ` · ${task.jobs_failed} failed` : ''}
      </Typography>
      {isActive(task.status) && (
        <LinearProgress
          variant={total ? 'determinate' : 'indeterminate'}
          value={total ? (100 * done) / total : 0}
          sx={{ mt: 0.5 }}
        />
      )}
    </Box>
  )
}

// Which workers are up, and what each one is running.
function WorkersBar({ workers, tasks, onSelect }) {
  if (workers === null) return null
  if (workers.length === 0) {
    return (
      <Alert severity="warning" sx={{ mb: 2 }}>
        No workers are running, so queued tasks will wait. Start one with <code>nauto worker</code>.
      </Alert>
    )
  }
  return (
    <Paper
      variant="outlined"
      sx={{ p: 1.5, mb: 2, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1 }}
      aria-label="workers"
      role="region"
    >
      <Typography variant="subtitle2" sx={{ mr: 1 }}>
        Workers
      </Typography>
      {workers.map((worker) => {
        const busy = Boolean(worker.task_id)
        const task = tasks.find((item) => item.id === worker.task_id)
        const name = worker.hostname ? `${worker.hostname}:${worker.pid}` : worker.name.slice(0, 8)
        return (
          <Chip
            key={worker.name}
            size="small"
            color={busy ? 'info' : 'default'}
            variant={busy ? 'filled' : 'outlined'}
            label={busy ? `${name} · running ${task?.title ?? worker.task_id}` : `${name} · ${worker.state}`}
            onClick={busy ? () => onSelect(worker.task_id) : undefined}
          />
        )
      })}
    </Paper>
  )
}

export default function TasksView({ tasks, loaded, onRefresh, selectedId, onSelect, onBack, onNotice }) {
  const now = useNow(tasks.some((task) => isActive(task.status)))
  const [workers, setWorkers] = useState(null)
  const loadWorkers = useCallback(async () => {
    try {
      setWorkers(await fetchWorkers())
    } catch {
      setWorkers(null) // the task list reports API problems
    }
  }, [])
  usePolling(loadWorkers, 5000, !selectedId)

  if (selectedId) {
    return <TaskDetail taskId={selectedId} onBack={onBack} onNotice={onNotice} />
  }
  return (
    <>
      <WorkersBar workers={workers} tasks={tasks} onSelect={onSelect} />
      <Paper variant="outlined">
        <Toolbar sx={{ gap: 1 }}>
          <Typography variant="h6" sx={{ flex: 1 }}>
            Tasks
          </Typography>
          <Tooltip title="Refresh">
            <IconButton aria-label="refresh tasks" onClick={onRefresh}>
              <RefreshIcon />
            </IconButton>
          </Tooltip>
        </Toolbar>
        <TableContainer>
          <Table size="small" aria-label="tasks">
            <TableHead>
              <TableRow>
                <TableCell>Status</TableCell>
                <TableCell>Task</TableCell>
                <TableCell>Kind</TableCell>
                <TableCell>Jobs</TableCell>
                <TableCell>Queued</TableCell>
                <TableCell>Duration</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {tasks.map((task) => (
                <TableRow
                  key={task.id}
                  hover
                  onClick={() => onSelect(task.id)}
                  sx={{ cursor: 'pointer' }}
                  data-testid={`task-${task.id}`}
                >
                  <TableCell>
                    <StatusChip status={task.status} />
                  </TableCell>
                  <TableCell>
                    <Typography variant="body2" sx={{ fontWeight: 500 }}>
                      {task.title || task.id}
                    </Typography>
                    {task.error && (
                      <Typography variant="caption" color="warning.main">
                        {task.error}
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell>{KINDS[task.kind] ?? task.kind ?? '—'}</TableCell>
                  <TableCell>
                    <JobCounts task={task} />
                  </TableCell>
                  <TableCell>{formatDateTime(task.created)}</TableCell>
                  <TableCell>{formatDuration(elapsed(task, now))}</TableCell>
                </TableRow>
              ))}
              {tasks.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} align="center" sx={{ py: 4, color: 'text.secondary' }}>
                    {loaded
                      ? 'No tasks yet: queue rows on the Run tab, or run a script.'
                      : 'Loading tasks…'}
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>
    </>
  )
}
