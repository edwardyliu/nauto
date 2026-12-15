import { useState } from 'react'
import Alert from '@mui/material/Alert'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Paper from '@mui/material/Paper'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'

import { signIn } from '../api.js'
import Logo from './Logo.jsx'

// Shown when the service wants its access token (NAUTO_API_TOKEN). Signing in sets an
// HttpOnly session cookie; the token itself is never stored by the page.
export default function SignIn({ onSignedIn }) {
  const [token, setToken] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await signIn(token)
      setToken('')
      onSignedIn()
    } catch (problem) {
      setError(problem.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Box sx={{ minHeight: '100vh', display: 'grid', placeItems: 'center', p: 2, bgcolor: 'background.default' }}>
      <Paper
        component="form"
        variant="outlined"
        onSubmit={submit}
        aria-label="sign in"
        sx={{ width: '100%', maxWidth: 420, p: 4, borderRadius: '14px', display: 'grid', gap: 2 }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
          <Logo size={36} />
          <Typography variant="h5" component="h1">
            Sign in to nauto
          </Typography>
        </Box>
        <Typography variant="body2" color="text.secondary">
          This service runs Python scripts on its workers, so it needs its access token. Ask
          whoever runs it, or find NAUTO_API_TOKEN in its .env file.
        </Typography>
        <TextField
          type="password"
          label="Access token"
          autoComplete="current-password"
          autoFocus
          fullWidth
          value={token}
          onChange={(event) => setToken(event.target.value)}
        />
        {error && <Alert severity="error">{error}</Alert>}
        <Button type="submit" variant="contained" size="large" disabled={busy || !token}>
          Sign in
        </Button>
      </Paper>
    </Box>
  )
}
