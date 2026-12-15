import { useState } from 'react'
import AddRounded from '@mui/icons-material/AddRounded'
import Autocomplete from '@mui/material/Autocomplete'
import Button from '@mui/material/Button'
import Checkbox from '@mui/material/Checkbox'
import Dialog from '@mui/material/Dialog'
import DialogActions from '@mui/material/DialogActions'
import DialogContent from '@mui/material/DialogContent'
import DialogContentText from '@mui/material/DialogContentText'
import DialogTitle from '@mui/material/DialogTitle'
import FormControlLabel from '@mui/material/FormControlLabel'
import Stack from '@mui/material/Stack'
import Switch from '@mui/material/Switch'
import TextField from '@mui/material/TextField'

const EMPTY = { usrId: '', orderId: '', lut: '', items: [] }

const label = (option) => `${option.env}: ${option.name}`

// Adds one row per selected catalog workflow (or one bare row when none is selected).
export default function AddOrderDialog({ catalog, onAdd }) {
  const [open, setOpen] = useState(false)
  const [keepOpen, setKeepOpen] = useState(false)
  const [cart, setCart] = useState(EMPTY)

  const update = (field) => (event) => setCart({ ...cart, [field]: event.target.value })

  const add = () => {
    const base = { usrId: cart.usrId, orderId: cart.orderId, lut: cart.lut }
    const items = cart.items.length ? cart.items : [{ env: '', name: '' }]
    onAdd(items.map((item) => ({ ...base, env: item.env, name: item.name })))
    setCart(EMPTY)
    setOpen(keepOpen)
  }

  return (
    <>
      <Button
        variant="contained"
        startIcon={<AddRounded />}
        aria-label="add rows"
        onClick={() => setOpen(true)}
      >
        Add rows
      </Button>
      <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="sm">
        <DialogTitle>Add rows</DialogTitle>
        <DialogContent>
          <DialogContentText variant="body2" sx={{ mb: 2 }}>
            A user ID runs the selected workflows for that user; an order ID looks the order up.
          </DialogContentText>
          <Stack spacing={2}>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <TextField autoFocus fullWidth label="User ID" onChange={update('usrId')} value={cart.usrId} />
              <TextField fullWidth label="Order ID" onChange={update('orderId')} value={cart.orderId} />
            </Stack>
            <Autocomplete
              disableCloseOnSelect
              fullWidth
              multiple
              options={catalog}
              getOptionLabel={label}
              isOptionEqualToValue={(a, b) => a.env === b.env && a.name === b.name}
              onChange={(_, items) => setCart({ ...cart, items })}
              value={cart.items}
              renderOption={({ key, ...props }, option, { selected }) => (
                <li key={key} {...props}>
                  <Checkbox size="small" checked={selected} sx={{ mr: 1 }} />
                  {label(option)}
                </li>
              )}
              renderInput={(params) => <TextField {...params} label="Workflows" />}
            />
            <TextField
              fullWidth
              label="Dictionary"
              helperText='Extra variables: key=value; key=value, or a JSON object such as {"url": "https://..."}'
              onChange={update('lut')}
              value={cart.lut}
            />
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2.5 }}>
          <FormControlLabel
            control={<Switch checked={keepOpen} onChange={(e) => setKeepOpen(e.target.checked)} />}
            label="Add more"
            sx={{ mr: 'auto' }}
          />
          <Button onClick={() => setOpen(false)}>Cancel</Button>
          <Button disabled={!(cart.usrId || cart.orderId)} onClick={add} variant="contained">
            Add
          </Button>
        </DialogActions>
      </Dialog>
    </>
  )
}
