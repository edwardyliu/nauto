import { useState } from 'react'
import CodeRounded from '@mui/icons-material/CodeRounded'
import DarkModeOutlined from '@mui/icons-material/DarkModeOutlined'
import FormatListBulletedRounded from '@mui/icons-material/FormatListBulletedRounded'
import LightModeOutlined from '@mui/icons-material/LightModeOutlined'
import MenuRounded from '@mui/icons-material/MenuRounded'
import LogoutRounded from '@mui/icons-material/LogoutRounded'
import NotificationsActiveRounded from '@mui/icons-material/NotificationsActiveRounded'
import NotificationsOffOutlined from '@mui/icons-material/NotificationsOffOutlined'
import PlayCircleOutlineRounded from '@mui/icons-material/PlayCircleOutlineRounded'
import SettingsBrightnessOutlined from '@mui/icons-material/SettingsBrightnessOutlined'
import AppBar from '@mui/material/AppBar'
import Box from '@mui/material/Box'
import Drawer from '@mui/material/Drawer'
import IconButton from '@mui/material/IconButton'
import List from '@mui/material/List'
import ListItemButton from '@mui/material/ListItemButton'
import ListItemIcon from '@mui/material/ListItemIcon'
import ListItemText from '@mui/material/ListItemText'
import ToggleButton from '@mui/material/ToggleButton'
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup'
import Toolbar from '@mui/material/Toolbar'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'
import { useColorScheme } from '@mui/material/styles'
import useMediaQuery from '@mui/material/useMediaQuery'

import { paletteColor } from '../theme.jsx'
import Logo from './Logo.jsx'

const WIDTH = 240
const NAV = [
  { tab: 'run', label: 'Run', icon: PlayCircleOutlineRounded },
  { tab: 'tasks', label: 'Tasks', icon: FormatListBulletedRounded },
  { tab: 'scripts', label: 'Scripts', icon: CodeRounded },
]

function Brand() {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
      <Logo size={30} />
      <Box sx={{ lineHeight: 1 }}>
        <Typography sx={{ fontWeight: 750, fontSize: 18, letterSpacing: '-0.02em', lineHeight: 1.1 }}>
          nauto
        </Typography>
        <Typography variant="caption" color="text.secondary" sx={{ lineHeight: 1.2 }}>
          browser automation
        </Typography>
      </Box>
    </Box>
  )
}

function WorkersSummary({ workers }) {
  if (workers === null) return null
  const busy = workers.filter((worker) => worker.task_id).length
  const none = workers.length === 0
  return (
    <Box
      sx={{
        px: 1.5,
        py: 1.25,
        borderRadius: '10px',
        border: 1,
        borderColor: 'divider',
        bgcolor: 'background.paper',
      }}
    >
      <Typography variant="overline" color="text.secondary" component="div" sx={{ lineHeight: 1.6 }}>
        Workers
      </Typography>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Box
          sx={(theme) => ({
            width: 8,
            height: 8,
            borderRadius: '50%',
            bgcolor: paletteColor(theme, none ? 'status.error' : busy ? 'status.running' : 'status.passed'),
            boxShadow: `0 0 0 3px ${theme.alpha(
              paletteColor(theme, none ? 'status.error' : busy ? 'status.running' : 'status.passed'),
              0.18,
            )}`,
          })}
        />
        <Typography variant="body2" sx={{ fontWeight: 500 }}>
          {none ? 'None running' : `${workers.length} online · ${busy} busy`}
        </Typography>
      </Box>
    </Box>
  )
}

function ModeSwitch() {
  const { mode, setMode } = useColorScheme()
  return (
    <ToggleButtonGroup
      size="small"
      exclusive
      value={mode ?? 'system'}
      onChange={(_, next) => next && setMode(next)}
      aria-label="color mode"
      sx={{ '& .MuiToggleButton-root': { px: 1, py: 0.5, border: 0, borderRadius: '8px !important' } }}
    >
      <Tooltip title="Light">
        <ToggleButton value="light" aria-label="light mode">
          <LightModeOutlined fontSize="small" />
        </ToggleButton>
      </Tooltip>
      <Tooltip title="Match the system">
        <ToggleButton value="system" aria-label="system mode">
          <SettingsBrightnessOutlined fontSize="small" />
        </ToggleButton>
      </Tooltip>
      <Tooltip title="Dark">
        <ToggleButton value="dark" aria-label="dark mode">
          <DarkModeOutlined fontSize="small" />
        </ToggleButton>
      </Tooltip>
    </ToggleButtonGroup>
  )
}

function Sidebar({ tab, onNavigate, activeCount, workers, desktop, onToggleDesktop, onSignOut }) {
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', p: 2, gap: 2 }}>
      <Box sx={{ px: 0.5, py: 0.5 }}>
        <Brand />
      </Box>
      <List component="nav" aria-label="sections" sx={{ p: 0, display: 'grid', gap: 0.5 }}>
        {NAV.map(({ tab: target, label, icon: Icon }) => {
          const selected = tab === target
          return (
            <ListItemButton
              key={target}
              component="a"
              href={`#/${target}`}
              selected={selected}
              aria-current={selected ? 'page' : undefined}
              onClick={(event) => {
                event.preventDefault()
                onNavigate(target)
              }}
              sx={{ py: 0.9 }}
            >
              <ListItemIcon>
                <Icon fontSize="small" />
              </ListItemIcon>
              <ListItemText
                primary={label}
                slotProps={{ primary: { sx: { fontWeight: selected ? 650 : 500, fontSize: 14.5 } } }}
              />
              {target === 'tasks' && activeCount > 0 && (
                <Box
                  component="span"
                  aria-label={`${activeCount} running`}
                  sx={(theme) => ({
                    minWidth: 22,
                    height: 22,
                    px: 0.75,
                    borderRadius: 999,
                    display: 'inline-grid',
                    placeItems: 'center',
                    fontSize: 12,
                    fontWeight: 700,
                    color: '#fff',
                    bgcolor: paletteColor(theme, 'status.running'),
                  })}
                >
                  {activeCount}
                </Box>
              )}
            </ListItemButton>
          )
        })}
      </List>
      <Box sx={{ flex: 1 }} />
      <WorkersSummary workers={workers} />
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <ModeSwitch />
        <Box sx={{ display: 'flex', gap: 0.5 }}>
          <Tooltip title={desktop ? 'Desktop notifications on' : 'Notify me on my desktop when tasks finish'}>
            <IconButton aria-label="desktop notifications" onClick={onToggleDesktop} size="small">
              {desktop ? (
                <NotificationsActiveRounded fontSize="small" color="primary" />
              ) : (
                <NotificationsOffOutlined fontSize="small" />
              )}
            </IconButton>
          </Tooltip>
          {onSignOut && (
            <Tooltip title="Sign out">
              <IconButton aria-label="sign out" onClick={onSignOut} size="small">
                <LogoutRounded fontSize="small" />
              </IconButton>
            </Tooltip>
          )}
        </Box>
      </Box>
    </Box>
  )
}

// Sidebar navigation on wide screens; a top bar with a drawer on narrow ones.
export default function AppShell({ children, ...props }) {
  const wide = useMediaQuery((theme) => theme.breakpoints.up('md'), { noSsr: true })
  const [open, setOpen] = useState(false)
  const paper = { width: WIDTH, borderRight: 1, borderColor: 'divider', bgcolor: 'surface.sunken' }

  return (
    <Box sx={{ display: 'flex', minHeight: '100vh', bgcolor: 'background.default' }}>
      {wide ? (
        <Drawer variant="permanent" sx={{ width: WIDTH, flexShrink: 0 }} slotProps={{ paper: { sx: paper } }}>
          <Sidebar {...props} />
        </Drawer>
      ) : (
        <>
          <AppBar
            position="fixed"
            sx={{ borderBottom: 1, borderColor: 'divider', bgcolor: 'background.paper' }}
          >
            <Toolbar sx={{ gap: 1 }}>
              <IconButton edge="start" aria-label="open navigation" onClick={() => setOpen(true)}>
                <MenuRounded />
              </IconButton>
              <Brand />
            </Toolbar>
          </AppBar>
          <Drawer open={open} onClose={() => setOpen(false)} slotProps={{ paper: { sx: paper } }}>
            <Sidebar
              {...props}
              onNavigate={(tab) => {
                setOpen(false)
                props.onNavigate(tab)
              }}
            />
          </Drawer>
        </>
      )}
      <Box component="main" sx={{ flex: 1, minWidth: 0, px: { xs: 2, sm: 3, lg: 5 }, py: { xs: 10, md: 4 } }}>
        <Box sx={{ maxWidth: 1400, mx: 'auto' }}>{children}</Box>
      </Box>
    </Box>
  )
}
