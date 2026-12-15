import { useEffect, useState } from 'react'
import InputBase from '@mui/material/InputBase'

// Edits locally and commits on blur, so typing does not re-render the whole table.
export default function EditableCell({ value, label, onCommit, placeholder = '' }) {
  const [draft, setDraft] = useState(value)

  useEffect(() => {
    setDraft(value)
  }, [value])

  return (
    <InputBase
      fullWidth
      value={draft}
      placeholder={placeholder}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={() => draft !== value && onCommit(draft)}
      slotProps={{ input: { 'aria-label': label } }}
      sx={(theme) => ({
        fontSize: 'inherit',
        px: 1,
        py: 0.25,
        mx: -1,
        borderRadius: '8px',
        transition: 'background-color 120ms, box-shadow 120ms',
        '&:hover': { bgcolor: theme.vars.palette.surface.hover },
        '&.Mui-focused': {
          bgcolor: theme.vars.palette.background.paper,
          boxShadow: `0 0 0 2px ${theme.alpha(theme.vars.palette.primary.main, 0.4)}`,
        },
      })}
    />
  )
}
