import { useId } from 'react'
import Box from '@mui/material/Box'

// The nauto mark: an "n" arch on a violet tile.
export default function Logo({ size = 30 }) {
  const gradient = `nauto-logo-${useId().replace(/[^A-Za-z0-9_-]/g, '')}` // unique per instance
  return (
    <Box
      component="svg"
      viewBox="0 0 32 32"
      aria-hidden
      sx={{ width: size, height: size, flexShrink: 0, display: 'block' }}
    >
      <defs>
        <linearGradient id={gradient} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#8f78ec" />
          <stop offset="1" stopColor="#5338c4" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill={`url(#${gradient})`} />
      <path
        d="M10.5 23V14.2a5.5 5.5 0 0 1 11 0V23"
        fill="none"
        stroke="#fff"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <circle cx="23.6" cy="9" r="2" fill="#fff" opacity="0.9" />
    </Box>
  )
}
