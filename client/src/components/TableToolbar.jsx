import { useRef } from 'react'
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded'
import DeleteSweepOutlined from '@mui/icons-material/DeleteSweepOutlined'
import FileDownloadRounded from '@mui/icons-material/FileDownloadRounded'
import FileUploadRounded from '@mui/icons-material/FileUploadRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import Box from '@mui/material/Box'
import IconButton from '@mui/material/IconButton'
import InputAdornment from '@mui/material/InputAdornment'
import TextField from '@mui/material/TextField'
import Tooltip from '@mui/material/Tooltip'
import Typography from '@mui/material/Typography'

export default function TableToolbar({
  filter,
  numSelected,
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
    <Box
      sx={(theme) => ({
        display: 'flex',
        alignItems: 'center',
        gap: 1,
        px: 2,
        py: 1.5,
        minHeight: 64,
        borderBottom: 1,
        borderColor: 'divider',
        bgcolor: highlighted ? theme.alpha(theme.vars.palette.primary.main, 0.08) : 'transparent',
      })}
    >
      {highlighted ? (
        <>
          <Typography variant="subtitle2" sx={{ flex: 1 }}>
            {numSelected} selected
          </Typography>
          <Tooltip title="Export selected rows as CSV">
            <IconButton aria-label="export selected rows" onClick={onExportSelected}>
              <FileDownloadRounded />
            </IconButton>
          </Tooltip>
          <Tooltip title="Delete selected rows">
            <IconButton aria-label="delete selected rows" color="error" onClick={onDeleteSelected}>
              <DeleteOutlineRounded />
            </IconButton>
          </Tooltip>
        </>
      ) : (
        <>
          <TextField
            size="small"
            placeholder={`Search ${total} row${total === 1 ? '' : 's'}`}
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            slotProps={{
              htmlInput: { 'aria-label': 'search rows' },
              input: {
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchRounded fontSize="small" />
                  </InputAdornment>
                ),
              },
            }}
            sx={{ flex: '0 1 320px' }}
          />
          <Box sx={{ flex: 1 }} />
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
            <IconButton aria-label="import csv" onClick={() => fileInput.current.click()}>
              <FileUploadRounded />
            </IconButton>
          </Tooltip>
          <Tooltip title="Export rows as CSV">
            <IconButton aria-label="export csv" onClick={onExport}>
              <FileDownloadRounded />
            </IconButton>
          </Tooltip>
          <Tooltip title="Remove all rows">
            <IconButton aria-label="clear rows" onClick={onClear}>
              <DeleteSweepOutlined />
            </IconButton>
          </Tooltip>
        </>
      )}
    </Box>
  )
}
