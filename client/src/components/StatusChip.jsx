import Chip from '@mui/material/Chip'
import CircularProgress from '@mui/material/CircularProgress'

import { STATUS } from '../status.js'

export default function StatusChip({ status, size = 'small' }) {
  const info = STATUS[status] ?? { label: status ?? 'unknown', color: 'default' }
  return (
    <Chip
      size={size}
      color={info.color}
      label={info.label}
      variant={status === 'queued' || status === 'skipped' ? 'outlined' : 'filled'}
      icon={status === 'running' ? <CircularProgress size={12} color="inherit" /> : undefined}
      data-status={status}
    />
  )
}
