import { useEffect, useState } from 'react'
import Container from '@mui/material/Container'

import { fetchCatalog, submitTask } from './api.js'
import Notification from './components/Notification.jsx'
import OrdersTable from './components/OrdersTable.jsx'

export default function App() {
  const [rows, setRows] = useState([])
  const [catalog, setCatalog] = useState([])
  const [receipt, setReceipt] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)

  useEffect(() => {
    let cancelled = false
    fetchCatalog()
      .then((keys) => !cancelled && setCatalog(keys))
      .catch((error) => !cancelled && setNotice({ severity: 'error', message: error.message }))
    return () => {
      cancelled = true
    }
  }, [])

  const submit = async (kind) => {
    setBusy(true)
    setNotice({ severity: 'info', message: 'Submitting your request...' })
    try {
      const taskId = await submitTask(kind, receipt, rows)
      setNotice({ severity: 'success', message: 'Request queued.', taskId })
    } catch (error) {
      setNotice({ severity: 'error', message: error.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Container maxWidth="xl" sx={{ py: 2 }}>
      <OrdersTable
        busy={busy}
        catalog={catalog}
        onScan={() => submit('scan')}
        onSend={() => submit('job')}
        onError={(message) => setNotice({ severity: 'error', message })}
        receipt={receipt}
        rows={rows}
        setReceipt={setReceipt}
        setRows={setRows}
      />
      <Notification notice={notice} onClose={() => setNotice(null)} />
    </Container>
  )
}
