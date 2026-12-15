import Box from '@mui/material/Box'

import { paletteColor } from '../theme.jsx'

// A thin segmented bar: passed and failed jobs over the remaining ones.
export default function OutcomeBar({ total, passed = 0, failed = 0, active = false }) {
  const done = Math.min(total, passed + failed)
  const share = (value) => (total ? `${(100 * value) / total}%` : '0%')
  return (
    <Box
      aria-hidden
      sx={(theme) => ({
        display: 'flex',
        gap: '2px',
        height: 6,
        borderRadius: 999,
        overflow: 'hidden',
        bgcolor: theme.vars.palette.surface.ring,
        mt: 0.75,
        '& > span': { display: 'block', height: '100%' },
        ...(active && done === 0
          ? {
              backgroundImage: `linear-gradient(90deg, transparent, ${theme.alpha(
                paletteColor(theme, 'status.running'),
                0.35,
              )}, transparent)`,
            }
          : {}),
      })}
    >
      {passed > 0 && (
        <Box component="span" sx={(theme) => ({ width: share(passed), bgcolor: paletteColor(theme, 'status.passed') })} />
      )}
      {failed > 0 && (
        <Box component="span" sx={(theme) => ({ width: share(failed), bgcolor: paletteColor(theme, 'status.failed') })} />
      )}
    </Box>
  )
}
