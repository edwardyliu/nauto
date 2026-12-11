import { useEffect, useState } from 'react'
import InputBase from '@mui/material/InputBase'

// Edits locally and commits on blur, so typing does not re-render the whole table.
export default function EditableCell({ value, label, onCommit }) {
  const [draft, setDraft] = useState(value)

  useEffect(() => {
    setDraft(value)
  }, [value])

  return (
    <InputBase
      fullWidth
      value={draft}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={() => draft !== value && onCommit(draft)}
      inputProps={{ 'aria-label': label }}
      sx={{ fontSize: 'inherit' }}
    />
  )
}
