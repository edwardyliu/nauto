import Alert from '@mui/material/Alert'
import Button from '@mui/material/Button'
import LinearProgress from '@mui/material/LinearProgress'
import Snackbar from '@mui/material/Snackbar'

// notice: { severity, message, taskId?, action?: { label, onClick } }
export default function Notification({ notice, onClose }) {
  const severity = notice?.severity ?? 'info'
  return (
    <Snackbar
      open={notice !== null}
      anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
      autoHideDuration={severity === 'info' ? null : 8000}
      onClose={(_, reason) => reason !== 'clickaway' && onClose()}
    >
      <Alert
        onClose={onClose}
        severity={severity}
        variant="filled"
        sx={{ minWidth: 320 }}
        action={
          notice?.action ? (
            <Button
              color="inherit"
              size="small"
              onClick={() => {
                notice.action.onClick()
                onClose()
              }}
            >
              {notice.action.label}
            </Button>
          ) : undefined
        }
      >
        {notice?.message}
        {notice?.taskId && (
          <>
            <br />
            Task ID: <strong data-testid="task-id">{notice.taskId}</strong>
          </>
        )}
        {severity === 'info' && <LinearProgress color="inherit" sx={{ mt: 1 }} />}
      </Alert>
    </Snackbar>
  )
}
