import { useRef } from 'react'
import DeleteIcon from '@mui/icons-material/Delete'
import DeleteSweepIcon from '@mui/icons-material/DeleteSweep'
import FileDownloadIcon from '@mui/icons-material/FileDownload'
import FileUploadIcon from '@mui/icons-material/FileUpload'
import SearchIcon from '@mui/icons-material/Search'
import Box from '@mui/material/Box'
import IconButton from '@mui/material/IconButton'
import InputAdornment from '@mui/material/InputAdornment'
import TextField from '@mui/material/TextField'
import Toolbar from '@mui/material/Toolbar'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'
import { alpha } from '@mui/material/styles'

import AddOrderDialog from './AddOrderDialog.jsx'

export default function TableToolbar({
  catalog,
  filter,
  numSelected,
  onAdd,
  onClear,
  onDeleteSelected,
  onExport,
  onExportSelected,
  onImport,
  setFilter,
  total,
}) {
  const fileInput = useRef(null)
  const highlighted = numSelected > 0

  return (
    <Toolbar
      sx={(theme) => ({
        gap: 1,
        bgcolor: highlighted ? alpha(theme.palette.secondary.main, 0.12) : 'transparent',
      })}
    >
      <AddOrderDialog catalog={catalog} onAdd={onAdd} />
      <Typography variant={highlighted ? 'subtitle1' : 'h6'} sx={{ flex: '1 1 100%' }}>
        {highlighted ? (
          `${numSelected} selected`
        ) : (
          <>
            <Box component="span" sx={{ fontWeight: 700, fontSize: '1.6em', mr: 1 }}>
              nauto
            </Box>
            job service
          </>
        )}
      </Typography>
      {highlighted ? (
        <>
          <Tooltip title="Export selected rows as CSV">
            <IconButton aria-label="export selected rows" onClick={onExportSelected}>
              <FileDownloadIcon />
            </IconButton>
          </Tooltip>
          <Tooltip title="Delete selected rows">
            <IconButton aria-label="delete selected rows" onClick={onDeleteSelected}>
              <DeleteIcon />
            </IconButton>
          </Tooltip>
        </>
      ) : (
        <>
          <input
            ref={fileInput}
            accept=".csv,text/csv"
            hidden
            type="file"
            onChange={(event) => {
              const [file] = event.target.files
              if (file) onImport(file)
              event.target.value = ''
            }}
          />
          <Tooltip title="Import rows from CSV">
            <IconButton aria-label="import csv" color="primary" onClick={() => fileInput.current.click()}>
              <FileUploadIcon />
            </IconButton>
          </Tooltip>
          <Tooltip title="Export rows as CSV">
            <IconButton aria-label="export csv" color="primary" onClick={onExport}>
              <FileDownloadIcon />
            </IconButton>
          </Tooltip>
          <Tooltip title="Remove all rows">
            <IconButton aria-label="clear rows" color="secondary" onClick={onClear}>
              <DeleteSweepIcon />
            </IconButton>
          </Tooltip>
          <TextField
            size="small"
            placeholder={`Search ${total} rows`}
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            slotProps={{
              htmlInput: { 'aria-label': 'search rows' },
              input: {
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchIcon fontSize="small" />
                  </InputAdornment>
                ),
              },
            }}
            sx={{ minWidth: 220 }}
          />
        </>
      )}
    </Toolbar>
  )
}
