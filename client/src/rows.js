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
  download(csv, filename)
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

function download(csv, filename) {
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

const RESULT_FIELDS = ['usrId', 'env', 'name', 'status', 'orderId', 'memos', 'error']

// Download a task's result rows as CSV (formula-like cells escaped).
// Python task results carry each run's return value: exported as JSON text.
export function exportResults(rows, filename) {
  const python = rows.some((row) => 'value' in row)
  const table = python
    ? rows.map((row) => ({
        job: row.usrId,
        task: row.name,
        status: row.status,
        value: row.value === undefined || row.value === null ? '' : JSON.stringify(row.value),
        error: row.error,
      }))
    : rows
  const columns = python ? ['job', 'task', 'status', 'value', 'error'] : RESULT_FIELDS
  download(Papa.unparse(table, { columns, escapeFormulae: true }), filename)
}

// Parse CSV text (header row first) into data rows for a direct run.
export function parseDataRows(text) {
  if (!text.trim()) return []
  const parsed = Papa.parse(text.trim(), { header: true, skipEmptyLines: 'greedy' })
  // A single column has no delimiter to detect; that is not a problem.
  const errors = parsed.errors.filter((error) => error.code !== 'UndetectableDelimiter')
  if (errors.length > 0) {
    const [first] = errors
    throw new Error(`data rows, line ${(first.row ?? 0) + 2}: ${first.message}`)
  }
  if (parsed.data.length > MAX_IMPORT_ROWS) {
    throw new Error(`more than ${MAX_IMPORT_ROWS} data rows`)
  }
  return parsed.data.map((row) =>
    Object.fromEntries(Object.entries(row).map(([key, value]) => [key.trim(), String(value ?? '')])),
  )
}
