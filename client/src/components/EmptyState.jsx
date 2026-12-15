import Box from '@mui/material/Box'
import Stack from '@mui/material/Stack'
import Typography from '@mui/material/Typography'

// A friendly placeholder for empty lists and unselected panes.
export default function EmptyState({ icon: Icon, title, children, actions, compact = false }) {
  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        textAlign: 'center',
        gap: 1,
        py: compact ? 4 : 7,
        px: 3,
        color: 'text.secondary',
      }}
    >
      {Icon && (
        <Box
          sx={(theme) => ({
            width: 52,
            height: 52,
            borderRadius: '50%',
            display: 'grid',
            placeItems: 'center',
            mb: 0.5,
            color: theme.vars.palette.primary.main,
            bgcolor: theme.alpha(theme.vars.palette.primary.main, 0.1),
          })}
        >
          <Icon />
        </Box>
      )}
      <Typography variant="subtitle1" color="text.primary">
        {title}
      </Typography>
      {children && (
        <Typography variant="body2" sx={{ maxWidth: 460 }}>
          {children}
        </Typography>
      )}
      {actions && (
        <Stack direction="row" spacing={1} sx={{ mt: 1.5 }}>
          {actions}
        </Stack>
      )}
    </Box>
  )
}
