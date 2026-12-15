import CancelRounded from '@mui/icons-material/CancelRounded'
import CheckCircleRounded from '@mui/icons-material/CheckCircleRounded'
import RemoveCircleOutlineRounded from '@mui/icons-material/RemoveCircleOutlineRounded'
import ScheduleRounded from '@mui/icons-material/ScheduleRounded'
import WarningAmberRounded from '@mui/icons-material/WarningAmberRounded'
import Box from '@mui/material/Box'
import CircularProgress from '@mui/material/CircularProgress'

import { STATUS } from '../status.js'
import { paletteColor } from '../theme.jsx'

const ICONS = {
  queued: ScheduleRounded,
  passed: CheckCircleRounded,
  failed: CancelRounded,
  error: WarningAmberRounded,
  skipped: RemoveCircleOutlineRounded,
  ignored: RemoveCircleOutlineRounded,
}

// A status pill: the colour marks the state, the icon and label say it (never colour alone).
export default function StatusChip({ status, size = 'small' }) {
  const label = STATUS[status]?.label ?? status ?? 'unknown'
  const tone = `status.${status in ICONS || status === 'running' ? status : 'queued'}`
  const Icon = ICONS[status] ?? ScheduleRounded
  const large = size !== 'small'
  return (
    <Box
      component="span"
      data-status={status}
      sx={(theme) => {
        const color = paletteColor(theme, tone)
        return {
          display: 'inline-flex',
          alignItems: 'center',
          gap: 0.75,
          height: large ? 30 : 24,
          px: large ? 1.25 : 1,
          borderRadius: 999,
          fontSize: large ? 14 : 12.5,
          fontWeight: 600,
          whiteSpace: 'nowrap',
          color: 'text.primary',
          bgcolor: theme.alpha(color, 0.12),
          border: '1px solid',
          borderColor: theme.alpha(color, 0.3),
          '& .status-icon': { color, fontSize: large ? 17 : 15 },
        }
      }}
    >
      {status === 'running' ? (
        <CircularProgress
          size={large ? 14 : 12}
          thickness={6}
          sx={(theme) => ({ color: paletteColor(theme, tone) })}
        />
      ) : (
        <Icon className="status-icon" />
      )}
      {label}
    </Box>
  )
}
