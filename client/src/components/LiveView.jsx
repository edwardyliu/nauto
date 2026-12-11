import { useEffect, useState } from 'react'
import Box from '@mui/material/Box'
import Paper from '@mui/material/Paper'
import Typography from '@mui/material/Typography'

import { frameUrl } from '../api.js'
import StatusChip from './StatusChip.jsx'

// The latest screenshot of a job's page, refreshed every second while it runs.
export default function LiveView({ taskId, job }) {
  const [version, setVersion] = useState(0)
  const [loaded, setLoaded] = useState(false)
  const running = job?.status === 'running'

  useEffect(() => {
    setVersion((current) => current + 1)
    setLoaded(false)
  }, [job?.id])

  useEffect(() => {
    if (!running) {
      setVersion((current) => current + 1) // fetch the final frame once
      return undefined
    }
    const timer = setInterval(() => setVersion((current) => current + 1), 1000)
    return () => clearInterval(timer)
  }, [running])

  if (!job) {
    return (
      <Paper variant="outlined" sx={{ p: 2, color: 'text.secondary' }}>
        Select a job to watch its browser.
      </Paper>
    )
  }
  const step = job.step
  return (
    <Paper variant="outlined" sx={{ p: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1, minHeight: 32 }}>
        <Typography variant="subtitle2" sx={{ flex: 1 }} noWrap title={job.name}>
          Live view · {job.name}
        </Typography>
        <StatusChip status={job.status} />
      </Box>
      <Box
        sx={{
          position: 'relative',
          bgcolor: 'grey.100',
          borderRadius: 1,
          overflow: 'hidden',
          aspectRatio: '16 / 9',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        {job.frame || running ? (
          <img
            key={job.id}
            alt={`live view of ${job.name}`}
            src={frameUrl(taskId, job.id, version)}
            onLoad={() => setLoaded(true)}
            onError={() => setLoaded(false)}
            style={{
              width: '100%',
              height: '100%',
              objectFit: 'contain',
              display: loaded ? 'block' : 'none',
            }}
          />
        ) : null}
        {!loaded && (
          <Typography variant="body2" color="text.secondary" sx={{ position: 'absolute' }}>
            {job.status === 'queued'
              ? 'Waiting for a browser…'
              : running
                ? 'Waiting for the first frame…'
                : 'No screenshot for this job (live view off or expired).'}
          </Typography>
        )}
      </Box>
      <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 1, minHeight: 20 }}>
        {running && step
          ? `${step.workflow} · step ${step.index + 1}: ${step.action}${step.label ? ` — ${step.label}` : ''}`
          : job.error
            ? `Error: ${job.error}`
            : running
              ? 'Starting…'
              : ''}
      </Typography>
    </Paper>
  )
}
