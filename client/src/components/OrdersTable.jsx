import { useMemo, useState } from 'react'
import CenterFocusWeakIcon from '@mui/icons-material/CenterFocusWeak'
import SendIcon from '@mui/icons-material/Send'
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
import EditableCell from './EditableCell.jsx'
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
    <Paper variant="outlined">
      <TableToolbar
        catalog={catalog}
        filter={filter}
        numSelected={selected.size}
        onAdd={(values) => setRows([...rows, ...values.map(makeRow)])}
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
        <Table size="small" aria-label="rows to run">
          <TableHead>
            <TableRow>
              <TableCell padding="checkbox">
                <Checkbox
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
                      onCommit={(value) => updateCell(row.id, column.id, value)}
                    />
                  </TableCell>
                ))}
              </TableRow>
            ))}
            {pageRows.length === 0 && (
              <TableRow>
                <TableCell colSpan={COLUMNS.length + 1} align="center" sx={{ py: 4, color: 'text.secondary' }}>
                  No rows yet: add some, or import a CSV with columns usrId, orderId, lut, env, name.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </TableContainer>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1, px: 2, py: 1 }}>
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
          sx={{ flex: 1 }}
        />
        {email && (
          <TextField
            label="Email report to"
            placeholder="optional"
            size="small"
            type="email"
            value={receipt}
            onChange={(event) => setReceipt(event.target.value)}
            sx={{ width: 280 }}
          />
        )}
        <Button
          color="secondary"
          disabled={busy || rows.length === 0}
          endIcon={<SendIcon />}
          onClick={onSend}
          variant="contained"
        >
          Send
        </Button>
        <Button
          disabled={busy || rows.length === 0}
          endIcon={<CenterFocusWeakIcon />}
          onClick={onScan}
          variant="contained"
        >
          Scan
        </Button>
      </Box>
    </Paper>
  )
}
