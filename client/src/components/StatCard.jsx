import Box from '@mui/material/Box'
import Paper from '@mui/material/Paper'
import Typography from '@mui/material/Typography'

import { paletteColor } from '../theme.jsx'

// A stat tile: label (with an optional status icon), a value and a short caption.
export default function StatCard({ label, value, caption, icon: Icon, tone }) {
  return (
    <Paper variant="outlined" sx={{ p: 2, borderRadius: '14px', minWidth: 0 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, color: 'text.secondary' }}>
        {Icon && (
          <Icon sx={(theme) => ({ fontSize: 18, color: tone ? paletteColor(theme, tone) : 'inherit' })} />
        )}
        <Typography variant="body2" sx={{ fontWeight: 500 }} noWrap>
          {label}
        </Typography>
      </Box>
      <Typography sx={{ fontSize: 28, fontWeight: 650, lineHeight: 1.15, mt: 1 }}>{value}</Typography>
      {caption && (
        <Typography variant="caption" color="text.secondary" component="div" noWrap>
          {caption}
        </Typography>
      )}
    </Paper>
  )
}
