import CssBaseline from '@mui/material/CssBaseline'
import { createTheme, ThemeProvider } from '@mui/material/styles'

export const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'
export const MONO =
  'ui-monospace, "Cascadia Code", "SF Mono", Menlo, Consolas, "Liberation Mono", monospace'

// theme.alpha() turns a colour variable into its "*Channel" variable; MUI generates those
// for its own palette colours only, so custom groups get theirs here.
function withChannels(group) {
  const out = { ...group }
  for (const [key, value] of Object.entries(group)) {
    if (/^#[0-9a-f]{6}$/i.test(value)) {
      const n = Number.parseInt(value.slice(1), 16)
      out[`${key}Channel`] = `${(n >> 16) & 255} ${(n >> 8) & 255} ${n & 255}`
    }
  }
  return out
}

// Light and dark are each selected, not flipped. Status colours come from a fixed status
// palette (good / critical / serious) and always appear with an icon and a label.
const light = {
  palette: {
    primary: { main: '#6a4ce2', light: '#8f78ec', dark: '#5338c4', contrastText: '#ffffff' },
    secondary: { main: '#2b2b2b', contrastText: '#ffffff' },
    info: { main: '#257de0' },
    success: { main: '#0aac23', dark: '#006c10' },
    warning: { main: '#fbb315', dark: '#8a5a00' },
    error: { main: '#dc3c3d', dark: '#b42324' },
    background: { default: '#f7f7f8', paper: '#ffffff' },
    text: { primary: '#191919', secondary: '#666666' },
    divider: 'rgba(11, 11, 11, 0.10)',
    status: withChannels({
      passed: '#0aac23',
      failed: '#dc3c3d',
      error: '#f18a59',
      running: '#257de0',
      queued: '#8a8a8a',
      skipped: '#8a8a8a',
      ignored: '#8a8a8a',
    }),
    surface: { sunken: '#f3f3f5', hover: 'rgba(11, 11, 11, 0.04)', ring: 'rgba(11, 11, 11, 0.10)' },
    code: { background: '#fcfcfd', gutter: '#f4f4f6', gutterText: '#a0a0a0', text: '#191919' },
    terminal: { background: '#121316', text: '#e8e8e8', dim: '#8d8d8d', accent: '#b3a6f4' },
  },
}

const dark = {
  palette: {
    primary: { main: '#9887ef', light: '#b3a6f4', dark: '#7a66e6', contrastText: '#0b0b0b' },
    secondary: { main: '#efefef', contrastText: '#0b0b0b' },
    info: { main: '#338ced' },
    success: { main: '#0aac23', light: '#53c556' },
    warning: { main: '#fbb315' },
    error: { main: '#dc3c3d', light: '#eb6263' },
    background: { default: '#0b0b0b', paper: '#161616' },
    text: { primary: '#efefef', secondary: '#9c9c9c' },
    divider: 'rgba(255, 255, 255, 0.10)',
    status: withChannels({
      passed: '#0aac23',
      failed: '#dc3c3d',
      error: '#f18a59',
      running: '#338ced',
      queued: '#7a7a7a',
      skipped: '#7a7a7a',
      ignored: '#7a7a7a',
    }),
    surface: { sunken: '#111111', hover: 'rgba(255, 255, 255, 0.05)', ring: 'rgba(255, 255, 255, 0.10)' },
    code: { background: '#101012', gutter: '#141416', gutterText: '#6e6e6e', text: '#e8e8e8' },
    terminal: { background: '#0c0d0f', text: '#e8e8e8', dim: '#7e7e7e', accent: '#b3a6f4' },
  },
}

// Resolve a palette path such as "status.passed" to its CSS variable (or value).
export function paletteColor(theme, path) {
  const palette = (theme.vars ?? theme).palette
  return path.split('.').reduce((node, key) => node?.[key], palette) ?? path
}

export const theme = createTheme({
  cssVariables: { colorSchemeSelector: 'data' },
  colorSchemes: { light, dark },
  shape: { borderRadius: 10 },
  typography: {
    fontFamily: FONT,
    h4: { fontWeight: 700, letterSpacing: '-0.02em' },
    h5: { fontWeight: 700, letterSpacing: '-0.015em' },
    h6: { fontWeight: 650, letterSpacing: '-0.01em' },
    subtitle1: { fontWeight: 600 },
    subtitle2: { fontWeight: 600 },
    button: { textTransform: 'none', fontWeight: 600, letterSpacing: 0 },
    overline: { fontWeight: 700, letterSpacing: '0.08em', lineHeight: 2 },
  },
  components: {
    MuiCssBaseline: {
      styleOverrides: (theme) => ({
        body: { WebkitFontSmoothing: 'antialiased', MozOsxFontSmoothing: 'grayscale' },
        '::selection': { background: theme.alpha(theme.vars.palette.primary.main, 0.25) },
        '*': { scrollbarWidth: 'thin', scrollbarColor: `${theme.vars.palette.divider} transparent` },
      }),
    },
    MuiPaper: {
      defaultProps: { elevation: 0 },
      styleOverrides: {
        root: { backgroundImage: 'none' },
        outlined: ({ theme }) => ({ borderColor: theme.vars.palette.divider }),
      },
    },
    MuiButton: {
      defaultProps: { disableElevation: true },
      styleOverrides: {
        root: { borderRadius: 8, paddingInline: 14 },
        sizeSmall: { paddingInline: 10 },
      },
    },
    MuiIconButton: { styleOverrides: { root: { borderRadius: 8 } } },
    MuiChip: { styleOverrides: { root: { fontWeight: 600 } } },
    MuiTableCell: {
      styleOverrides: {
        root: ({ theme }) => ({ borderColor: theme.vars.palette.divider }),
        head: ({ theme }) => ({
          fontSize: 12,
          fontWeight: 600,
          letterSpacing: '0.03em',
          textTransform: 'uppercase',
          color: theme.vars.palette.text.secondary,
          backgroundColor: theme.vars.palette.surface.sunken,
          whiteSpace: 'nowrap',
        }),
        body: { fontVariantNumeric: 'tabular-nums' },
      },
    },
    MuiTableRow: {
      styleOverrides: {
        root: ({ theme }) => ({
          '&.MuiTableRow-hover:hover': { backgroundColor: theme.vars.palette.surface.hover },
          '&:last-child td': { borderBottom: 0 },
        }),
      },
    },
    MuiOutlinedInput: { styleOverrides: { root: { borderRadius: 8 } } },
    MuiTooltip: {
      defaultProps: { arrow: true },
      styleOverrides: { tooltip: { fontSize: 12, borderRadius: 6 } },
    },
    MuiAlert: { styleOverrides: { root: { borderRadius: 10 } } },
    MuiLinearProgress: {
      styleOverrides: { root: { height: 6, borderRadius: 999 }, bar: { borderRadius: 999 } },
    },
    MuiDialog: { styleOverrides: { paper: { borderRadius: 16 } } },
    MuiDialogTitle: { styleOverrides: { root: { fontWeight: 700, fontSize: 18 } } },
    MuiListItemButton: {
      styleOverrides: {
        root: ({ theme }) => ({
          borderRadius: 8,
          '&.Mui-selected': {
            backgroundColor: theme.alpha(theme.vars.palette.primary.main, 0.12),
            color: theme.vars.palette.primary.main,
            '& .MuiListItemIcon-root': { color: theme.vars.palette.primary.main },
          },
          '&.Mui-selected:hover': {
            backgroundColor: theme.alpha(theme.vars.palette.primary.main, 0.18),
          },
        }),
      },
    },
    MuiListItemIcon: { styleOverrides: { root: { minWidth: 36 } } },
    MuiAccordion: {
      defaultProps: { disableGutters: true, elevation: 0 },
      styleOverrides: { root: { '&::before': { display: 'none' }, backgroundColor: 'transparent' } },
    },
    MuiAppBar: { defaultProps: { elevation: 0, color: 'inherit' } },
    MuiDrawer: { styleOverrides: { paper: { backgroundImage: 'none' } } },
    MuiSnackbar: { defaultProps: { anchorOrigin: { vertical: 'bottom', horizontal: 'right' } } },
  },
})

// The app's theme, with a light/dark/system mode remembered in localStorage.
export function AppTheme({ children }) {
  return (
    <ThemeProvider theme={theme} defaultMode="system" modeStorageKey="nauto-mode" disableTransitionOnChange>
      <CssBaseline enableColorScheme />
      {children}
    </ThemeProvider>
  )
}
