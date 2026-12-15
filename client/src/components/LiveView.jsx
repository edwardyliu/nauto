import { useEffect, useState } from 'react'
import MonitorRounded from '@mui/icons-material/MonitorRounded'
import Box from '@mui/material/Box'
import Paper from '@mui/material/Paper'
import Typography from '@mui/material/Typography'
import { keyframes } from '@mui/material/styles'

import { frameUrl } from '../api.js'
import { MONO, paletteColor } from '../theme.jsx'
import StatusChip from './StatusChip.jsx'

const pulse = keyframes`
  0% { box-shadow: 0 0 0 0 rgba(51, 140, 237, 0.55); }
  70% { box-shadow: 0 0 0 7px rgba(51, 140, 237, 0); }
  100% { box-shadow: 0 0 0 0 rgba(51, 140, 237, 0); }
`

function LiveBadge() {
  return (
    <Box
      sx={(theme) => ({
        display: 'inline-flex',
        alignItems: 'center',
        gap: 0.75,
        px: 1,
        height: 22,
        borderRadius: 999,
        fontSize: 11,
        fontWeight: 700,
        letterSpacing: '0.06em',
        textTransform: 'uppercase',
        color: paletteColor(theme, 'status.running'),
        bgcolor: theme.alpha(paletteColor(theme, 'status.running'), 0.12),
      })}
    >
      <Box
        sx={(theme) => ({
          width: 7,
          height: 7,
          borderRadius: '50%',
          bgcolor: paletteColor(theme, 'status.running'),
          animation: `${pulse} 1.6s ease-out infinite`,
        })}
      />
      Live
    </Box>
  )
}

// The latest screenshot of a job's page, in a browser frame, refreshed every second.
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
      <Paper variant="outlined" sx={{ p: 3, borderRadius: '14px', color: 'text.secondary' }}>
        Select a job to watch its browser.
      </Paper>
    )
  }
  const step = job.step
  const address =
    running && step
      ? `${step.workflow} · step ${step.index + 1}: ${step.action}${step.label ? ` — ${step.label}` : ''}`
      : running
        ? 'Starting…'
        : job.name
  return (
    <Paper variant="outlined" sx={{ p: 2, borderRadius: '14px', minWidth: 0 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1.5, minHeight: 30 }}>
        <Typography variant="subtitle2" sx={{ flex: 1, minWidth: 0 }} noWrap title={job.name}>
          Live view · {job.name}
        </Typography>
        {running && <LiveBadge />}
        <StatusChip status={job.status} />
      </Box>
      <Box
        sx={(theme) => ({
          borderRadius: '10px',
          overflow: 'hidden',
          border: 1,
          borderColor: 'divider',
          bgcolor: theme.vars.palette.surface.sunken,
        })}
      >
        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            gap: 1.25,
            px: 1.5,
            height: 36,
            borderBottom: 1,
            borderColor: 'divider',
          }}
        >
          <Box sx={{ display: 'flex', gap: 0.75 }} aria-hidden>
            {[0, 1, 2].map((dot) => (
              <Box key={dot} sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: 'divider' }} />
            ))}
          </Box>
          <Box
            sx={{
              flex: 1,
              minWidth: 0,
              height: 24,
              px: 1.25,
              display: 'flex',
              alignItems: 'center',
              borderRadius: 999,
              bgcolor: 'background.paper',
              border: 1,
              borderColor: 'divider',
              fontFamily: MONO,
              fontSize: 12,
              color: 'text.secondary',
            }}
          >
            <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {address}
            </Box>
          </Box>
        </Box>
        <Box
          sx={{
            position: 'relative',
            aspectRatio: '16 / 9',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            bgcolor: 'background.default',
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
            <Box
              sx={{
                position: 'absolute',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 1,
                color: 'text.secondary',
                textAlign: 'center',
                px: 3,
              }}
            >
              <MonitorRounded sx={{ fontSize: 36, opacity: 0.6 }} />
              <Typography variant="body2">
                {job.status === 'queued'
                  ? 'Waiting for a browser…'
                  : running
                    ? 'Waiting for the first frame…'
                    : 'No screenshot for this job (live view off or expired).'}
              </Typography>
            </Box>
          )}
        </Box>
      </Box>
      {job.error && !running && (
        <Typography
          variant="body2"
          sx={(theme) => ({ mt: 1.5, color: paletteColor(theme, 'status.failed'), overflowWrap: 'anywhere' })}
        >
          Error: {job.error}
        </Typography>
      )}
    </Paper>
  )
}
