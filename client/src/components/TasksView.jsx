import CancelRounded from '@mui/icons-material/CancelRounded'
import CheckCircleRounded from '@mui/icons-material/CheckCircleRounded'
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded'
import DnsRounded from '@mui/icons-material/DnsRounded'
import FormatListBulletedRounded from '@mui/icons-material/FormatListBulletedRounded'
import PlayCircleOutlineRounded from '@mui/icons-material/PlayCircleOutlineRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import ScheduleRounded from '@mui/icons-material/ScheduleRounded'
import WarningAmberRounded from '@mui/icons-material/WarningAmberRounded'
import Alert from '@mui/material/Alert'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Chip from '@mui/material/Chip'
import Paper from '@mui/material/Paper'
import Table from '@mui/material/Table'
import TableBody from '@mui/material/TableBody'
import TableCell from '@mui/material/TableCell'
import TableContainer from '@mui/material/TableContainer'
import TableHead from '@mui/material/TableHead'
import TableRow from '@mui/material/TableRow'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'

import { useNow } from '../hooks.js'
import { elapsed, formatDateTime, formatDuration, formatRelative, isActive } from '../status.js'
import { MONO, paletteColor } from '../theme.jsx'
import EmptyState from './EmptyState.jsx'
import OutcomeBar from './OutcomeBar.jsx'
import PageHeader from './PageHeader.jsx'
import StatCard from './StatCard.jsx'
import StatusChip from './StatusChip.jsx'
import TaskDetail from './TaskDetail.jsx'

const KINDS = { job: 'users', scan: 'orders', run: 'run' }

export function JobCounts({ task }) {
  const total = task.jobs_total || 0
  const done = task.jobs_done || 0
  return (
    <Box sx={{ minWidth: 150 }}>
      <Typography variant="body2">
        {done}/{total} done
        {task.jobs_failed ? ` · ${task.jobs_failed} failed` : ''}
      </Typography>
      <OutcomeBar
        total={total}
        passed={task.jobs_passed || 0}
        failed={task.jobs_failed || 0}
        active={isActive(task.status)}
      />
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
      sx={{ p: 1.5, mb: 2, borderRadius: '14px', display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1 }}
      aria-label="workers"
      role="region"
    >
      <Typography variant="subtitle2" sx={{ mr: 0.5, display: 'flex', alignItems: 'center', gap: 0.75 }}>
        <DnsRounded fontSize="small" sx={{ color: 'text.secondary' }} />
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
            variant="outlined"
            icon={
              <Box
                component="span"
                sx={(theme) => ({
                  width: 8,
                  height: 8,
                  borderRadius: '50%',
                  ml: '8px !important',
                  bgcolor: paletteColor(theme, busy ? 'status.running' : 'status.passed'),
                })}
              />
            }
            label={busy ? `${name} · running ${task?.title ?? worker.task_id}` : `${name} · ${worker.state}`}
            onClick={busy ? () => onSelect(worker.task_id) : undefined}
            sx={{ fontFamily: MONO, fontWeight: 500, fontSize: 12 }}
          />
        )
      })}
    </Paper>
  )
}

function Stats({ tasks, workers }) {
  const count = (status) => tasks.filter((task) => task.status === status).length
  const errors = count('error')
  const busy = (workers ?? []).filter((worker) => worker.task_id).length
  const scope = tasks.length === 1 ? 'of the latest task' : `of the latest ${tasks.length} tasks`
  return (
    <Box
      role="region"
      aria-label="task summary"
      sx={{
        display: 'grid',
        gap: 2,
        mb: 2,
        gridTemplateColumns: {
          xs: 'repeat(2, minmax(0, 1fr))',
          sm: 'repeat(3, minmax(0, 1fr))',
          lg: 'repeat(5, minmax(0, 1fr))',
        },
      }}
    >
      <StatCard
        label="Running"
        value={count('running')}
        caption="right now"
        icon={PlayCircleOutlineRounded}
        tone="status.running"
      />
      <StatCard
        label="Queued"
        value={count('queued')}
        caption="waiting for a worker"
        icon={ScheduleRounded}
        tone="status.queued"
      />
      <StatCard label="Passed" value={count('passed')} caption={scope} icon={CheckCircleRounded} tone="status.passed" />
      <StatCard
        label="Failed"
        value={count('failed') + errors}
        caption={errors ? `${errors} stopped with an error` : scope}
        icon={errors ? WarningAmberRounded : CancelRounded}
        tone={errors ? 'status.error' : 'status.failed'}
      />
      <StatCard
        label="Workers"
        value={workers === null ? '—' : workers.length}
        caption={workers === null ? 'unknown' : `${busy} busy · ${workers.length - busy} idle`}
        icon={DnsRounded}
      />
    </Box>
  )
}

export default function TasksView({
  tasks,
  loaded,
  onRefresh,
  selectedId,
  onSelect,
  onBack,
  onNotice,
  workers = null,
}) {
  const now = useNow(tasks.some((task) => isActive(task.status)))
  if (selectedId) {
    return <TaskDetail taskId={selectedId} onBack={onBack} onNotice={onNotice} />
  }
  return (
    <>
      <PageHeader
        title="Tasks"
        subtitle="Runs queued from the Run and Scripts pages or the API. The list updates live; open a task to watch its browsers and logs."
        actions={
          <Button variant="outlined" startIcon={<RefreshRounded />} aria-label="refresh tasks" onClick={onRefresh}>
            Refresh
          </Button>
        }
      />
      <Stats tasks={tasks} workers={workers} />
      <WorkersBar workers={workers} tasks={tasks} onSelect={onSelect} />
      <Paper variant="outlined" sx={{ borderRadius: '14px', overflow: 'hidden' }}>
        <TableContainer>
          <Table aria-label="tasks" sx={{ '& td': { py: 1.5 } }}>
            <TableHead>
              <TableRow>
                <TableCell>Task</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Jobs</TableCell>
                <TableCell>Queued</TableCell>
                <TableCell>Duration</TableCell>
                <TableCell padding="checkbox" />
              </TableRow>
            </TableHead>
            <TableBody>
              {tasks.map((task) => (
                <TableRow
                  key={task.id}
                  hover
                  onClick={() => onSelect(task.id)}
                  sx={{
                    cursor: 'pointer',
                    '&:hover .row-chevron': { color: 'text.primary', transform: 'translateX(2px)' },
                  }}
                  data-testid={`task-${task.id}`}
                >
                  <TableCell sx={{ maxWidth: 420 }}>
                    <Typography variant="body2" sx={{ fontWeight: 600, overflowWrap: 'anywhere' }}>
                      {task.title || task.id}
                    </Typography>
                    <Typography variant="caption" color="text.secondary" component="div">
                      {KINDS[task.kind] ?? task.kind ?? 'task'} ·{' '}
                      <Box component="span" sx={{ fontFamily: MONO }}>
                        {task.id.slice(0, 8)}
                      </Box>
                    </Typography>
                    {task.error && (
                      <Typography
                        variant="caption"
                        component="div"
                        sx={(theme) => ({ color: paletteColor(theme, 'status.error'), mt: 0.25 })}
                      >
                        {task.error}
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell>
                    <StatusChip status={task.status} />
                  </TableCell>
                  <TableCell>
                    <JobCounts task={task} />
                  </TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>
                    <Tooltip title={formatDateTime(task.created)}>
                      <span>{formatRelative(task.created, now)}</span>
                    </Tooltip>
                  </TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>{formatDuration(elapsed(task, now))}</TableCell>
                  <TableCell padding="checkbox">
                    <ChevronRightRounded
                      className="row-chevron"
                      sx={{ color: 'text.disabled', transition: 'transform 120ms, color 120ms', display: 'block' }}
                    />
                  </TableCell>
                </TableRow>
              ))}
              {tasks.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} sx={{ borderBottom: 0 }}>
                    <EmptyState
                      icon={FormatListBulletedRounded}
                      title={loaded ? 'No tasks yet' : 'Loading tasks…'}
                      compact
                    >
                      {loaded ? 'Queue rows on the Run page, or run a script from the Scripts page.' : null}
                    </EmptyState>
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
