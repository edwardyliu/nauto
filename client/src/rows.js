import Papa from 'papaparse'

export const COLUMNS = [
  { id: 'usrId', label: 'User ID' },
  { id: 'orderId', label: 'Order ID' },
  { id: 'lut', label: 'Dictionary' },
  { id: 'env', label: 'Environment' },
  { id: 'name', label: 'Workflow' },
]

const FIELDS = COLUMNS.map((column) => column.id)
const MAX_IMPORT_ROWS = 5000

export function makeRow(values = {}) {
  const row = { id: crypto.randomUUID() }
  for (const field of FIELDS) {
    row[field] = values[field] == null ? '' : String(values[field])
  }
  return row
}

// Parse a CSV file into table rows; unknown columns are ignored.
export async function importCsv(file) {
  const text = await file.text()
  const parsed = Papa.parse(text, { header: true, skipEmptyLines: 'greedy' })
  if (parsed.data.length > MAX_IMPORT_ROWS) {
    throw new Error(`the file has more than ${MAX_IMPORT_ROWS} rows`)
  }
  return parsed.data.map((values) => makeRow(values))
}

// Download rows as CSV. Cells that a spreadsheet would run as formulas are escaped.
export function exportCsv(rows, filename) {
  const csv = Papa.unparse(
    rows.map(({ id: _id, ...row }) => row),
    { columns: FIELDS, escapeFormulae: true },
  )
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

export function matches(row, query) {
  if (!query) return true
  const needle = query.toLowerCase()
  return FIELDS.some((field) => row[field].toLowerCase().includes(needle))
}

export function compareBy(field, direction) {
  const sign = direction === 'desc' ? -1 : 1
  return (a, b) => sign * a[field].localeCompare(b[field], undefined, { numeric: true })
}
