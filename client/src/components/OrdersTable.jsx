import { useMemo, useState } from 'react'
import CenterFocusWeakRounded from '@mui/icons-material/CenterFocusWeakRounded'
import InboxOutlined from '@mui/icons-material/InboxOutlined'
import SendRounded from '@mui/icons-material/SendRounded'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Checkbox from '@mui/material/Checkbox'
import Paper from '@mui/material/Paper'
import Table from '@mui/material/Table'
import TableBody from '@mui/material/TableBody'
import TableCell from '@mui/material/TableCell'
import TableContainer from '@mui/material/TableContainer'
import TableHead from '@mui/material/TableHead'
import TablePagination from '@mui/material/TablePagination'
import TableRow from '@mui/material/TableRow'
import TableSortLabel from '@mui/material/TableSortLabel'
import TextField from '@mui/material/TextField'

import { COLUMNS, compareBy, exportCsv, importCsv, makeRow, matches } from '../rows.js'
import AddOrderDialog from './AddOrderDialog.jsx'
import EditableCell from './EditableCell.jsx'
import EmptyState from './EmptyState.jsx'
import PageHeader from './PageHeader.jsx'
import TableToolbar from './TableToolbar.jsx'

export default function OrdersTable({
  busy,
  catalog,
  email = true,
  onError,
  onScan,
  onSend,
  receipt,
  rows,
  setReceipt,
  setRows,
}) {
  const [selected, setSelected] = useState(() => new Set())
  const [filter, setFilter] = useState('')
  const [sort, setSort] = useState({ by: 'usrId', direction: 'asc' })
  const [page, setPage] = useState(0)
  const [rowsPerPage, setRowsPerPage] = useState(10)

  const visible = useMemo(
    () => rows.filter((row) => matches(row, filter)).sort(compareBy(sort.by, sort.direction)),
    [rows, filter, sort],
  )
  const pageCount = Math.max(1, Math.ceil(visible.length / rowsPerPage))
  const currentPage = Math.min(page, pageCount - 1)
  const pageRows = visible.slice(currentPage * rowsPerPage, (currentPage + 1) * rowsPerPage)
  const allVisibleSelected = visible.length > 0 && visible.every((row) => selected.has(row.id))

  const toggle = (id) => {
    const next = new Set(selected)
    next.has(id) ? next.delete(id) : next.add(id)
    setSelected(next)
  }
  const toggleAll = () => {
    setSelected(allVisibleSelected ? new Set() : new Set(visible.map((row) => row.id)))
  }
  const updateCell = (id, field, value) => {
    setRows(rows.map((row) => (row.id === id ? { ...row, [field]: value } : row)))
  }
  const sortBy = (field) => {
    setSort((current) => ({
      by: field,
      direction: current.by === field && current.direction === 'asc' ? 'desc' : 'asc',
    }))
  }
  const selectedRows = rows.filter((row) => selected.has(row.id))

  return (
    <>
      <PageHeader
        title="Run catalog workflows"
        subtitle="List users and orders with the workflows to run for them, then queue the table. Each user's rows run in one isolated browser session, and users run in parallel."
        actions={<AddOrderDialog catalog={catalog} onAdd={(values) => setRows([...rows, ...values.map(makeRow)])} />}
      />
      <Paper variant="outlined" sx={{ borderRadius: '14px', overflow: 'hidden' }}>
        <TableToolbar
          filter={filter}
          numSelected={selected.size}
          onClear={() => {
            setRows([])
            setSelected(new Set())
          }}
          onDeleteSelected={() => {
            setRows(rows.filter((row) => !selected.has(row.id)))
            setSelected(new Set())
          }}
          onExport={() => exportCsv(rows, 'nauto.csv')}
          onExportSelected={() => exportCsv(selectedRows, 'nauto-selection.csv')}
          onImport={(file) =>
            importCsv(file)
              .then((imported) => setRows([...rows, ...imported]))
              .catch((error) => onError(`Import failed: ${error.message}`))
          }
          setFilter={(value) => {
            setFilter(value)
            setPage(0)
          }}
          total={rows.length}
        />
        <TableContainer>
          <Table size="small" aria-label="rows to run" sx={{ '& td, & th': { py: 1 } }}>
            <TableHead>
              <TableRow>
                <TableCell padding="checkbox">
                  <Checkbox
                    size="small"
                    checked={allVisibleSelected}
                    indeterminate={selected.size > 0 && !allVisibleSelected}
                    onChange={toggleAll}
                    slotProps={{ input: { 'aria-label': 'select all rows' } }}
                  />
                </TableCell>
                {COLUMNS.map((column) => (
                  <TableCell key={column.id} sortDirection={sort.by === column.id ? sort.direction : false}>
                    <TableSortLabel
                      active={sort.by === column.id}
                      direction={sort.by === column.id ? sort.direction : 'asc'}
                      onClick={() => sortBy(column.id)}
                    >
                      {column.label}
                    </TableSortLabel>
                  </TableCell>
                ))}
              </TableRow>
            </TableHead>
            <TableBody>
              {pageRows.map((row) => (
                <TableRow key={row.id} hover selected={selected.has(row.id)}>
                  <TableCell padding="checkbox">
                    <Checkbox
                      size="small"
                      checked={selected.has(row.id)}
                      onChange={() => toggle(row.id)}
                      slotProps={{ input: { 'aria-label': `select row ${row.usrId || row.orderId}` } }}
                    />
                  </TableCell>
                  {COLUMNS.map((column) => (
                    <TableCell key={column.id}>
                      <EditableCell
                        label={column.label}
                        value={row[column.id]}
                        placeholder="—"
                        onCommit={(value) => updateCell(row.id, column.id, value)}
                      />
                    </TableCell>
                  ))}
                </TableRow>
              ))}
              {pageRows.length === 0 && (
                <TableRow>
                  <TableCell colSpan={COLUMNS.length + 1} sx={{ borderBottom: 0 }}>
                    <EmptyState icon={InboxOutlined} title={rows.length ? 'No matching rows' : 'No rows yet'} compact>
                      {rows.length
                        ? 'Nothing matches your search.'
                        : 'Add rows, or import a CSV with the columns usrId, orderId, lut, env and name.'}
                    </EmptyState>
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
        <Box
          sx={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 1.5,
            px: 2,
            py: 1.5,
            borderTop: 1,
            borderColor: 'divider',
            bgcolor: 'surface.sunken',
          }}
        >
          <TablePagination
            component="div"
            count={visible.length}
            page={currentPage}
            rowsPerPage={rowsPerPage}
            rowsPerPageOptions={[5, 10, 25, 50, 100]}
            onPageChange={(_, next) => setPage(next)}
            onRowsPerPageChange={(event) => {
              setRowsPerPage(Number(event.target.value))
              setPage(0)
            }}
            showFirstButton
            showLastButton
            sx={{ flex: 1, border: 0, '& .MuiTablePagination-toolbar': { pl: 0 } }}
          />
          {email && (
            <TextField
              label="Email report to"
              placeholder="optional"
              size="small"
              type="email"
              value={receipt}
              onChange={(event) => setReceipt(event.target.value)}
              sx={{ width: 260, bgcolor: 'background.paper', borderRadius: '10px' }}
            />
          )}
          <Button
            variant="outlined"
            disabled={busy || rows.length === 0}
            startIcon={<CenterFocusWeakRounded />}
            onClick={onScan}
          >
            Scan
          </Button>
          <Button
            variant="contained"
            disabled={busy || rows.length === 0}
            endIcon={<SendRounded />}
            onClick={onSend}
          >
            Send
          </Button>
        </Box>
      </Paper>
    </>
  )
}
