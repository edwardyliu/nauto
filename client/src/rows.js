import Papa from 'papaparse'

const MAX_IMPORT_ROWS = 5000

function download(csv, filename) {
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

// Download a run's result rows as CSV (returned values as JSON text). Cells that a
// spreadsheet would run as formulas are escaped.
export function exportResults(rows, filename) {
  const table = rows.map((row) => ({
    job: row.name,
    browser: row.browser ?? '',
    status: row.status,
    value: row.value === undefined || row.value === null ? '' : JSON.stringify(row.value),
    error: row.error ?? '',
  }))
  const columns = ['job', 'browser', 'status', 'value', 'error']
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
