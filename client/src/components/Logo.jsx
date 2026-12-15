import { useId } from 'react'
import Box from '@mui/material/Box'

// The nauto mark: an "n" drawn as a path, ending under a pointer, on a violet tile.
// Same artwork as assets/brand/nauto-mark.svg and public/favicon.svg.
export default function Logo({ size = 30 }) {
  const id = useId().replace(/[^A-Za-z0-9_-]/g, '') // gradient ids, unique per instance
  return (
    <Box
      component="svg"
      viewBox="0 0 64 64"
      aria-hidden
      sx={{ width: size, height: size, flexShrink: 0, display: 'block' }}
    >
      <defs>
        <linearGradient id={`bg${id}`} x1="8" y1="2" x2="58" y2="62" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#8B6CFF" />
          <stop offset="0.55" stopColor="#6A4CE2" />
          <stop offset="1" stopColor="#3F22B8" />
        </linearGradient>
        <linearGradient id={`shine${id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#fff" stopOpacity="0.22" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="15" fill={`url(#bg${id})`} />
      <path d="M1 15A14 14 0 0 1 15 1h34a14 14 0 0 1 14 14v9H1z" fill={`url(#shine${id})`} />
      <path
        d="M19 17.5V47M19 31a13 13 0 0 1 26 0v8.5"
        fill="none"
        stroke="#fff"
        strokeWidth="6.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        transform="translate(44.6 40.2) scale(.86) translate(-41.5 -37.5)"
        d="M41.5 37.5 54 49.2l-6.1 .6 3.4 7.1-3.3 1.6-3.4-7.2-4.4 4.2z"
        fill="#5EEAD4"
        stroke="#1E1250"
        strokeWidth="2.2"
        strokeLinejoin="round"
      />
    </Box>
  )
}
