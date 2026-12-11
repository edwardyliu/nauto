import { useState } from 'react'
import AddBoxIcon from '@mui/icons-material/AddBox'
import Autocomplete from '@mui/material/Autocomplete'
import Button from '@mui/material/Button'
import Checkbox from '@mui/material/Checkbox'
import Dialog from '@mui/material/Dialog'
import DialogActions from '@mui/material/DialogActions'
import DialogContent from '@mui/material/DialogContent'
import DialogContentText from '@mui/material/DialogContentText'
import DialogTitle from '@mui/material/DialogTitle'
import FormControlLabel from '@mui/material/FormControlLabel'
import IconButton from '@mui/material/IconButton'
import Switch from '@mui/material/Switch'
import TextField from '@mui/material/TextField'
import Tooltip from '@mui/material/Tooltip'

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
      <Tooltip title="Add rows">
        <IconButton aria-label="add rows" onClick={() => setOpen(true)}>
          <AddBoxIcon />
        </IconButton>
      </Tooltip>
      <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="md">
        <DialogTitle>Add rows</DialogTitle>
        <DialogContent>
          <DialogContentText>
            A user ID runs the selected workflows for that user; an order ID looks the order up.
          </DialogContentText>
          <TextField
            autoFocus
            fullWidth
            label="User ID"
            margin="normal"
            onChange={update('usrId')}
            value={cart.usrId}
            variant="filled"
          />
          <TextField
            fullWidth
            label="Order ID"
            margin="normal"
            onChange={update('orderId')}
            value={cart.orderId}
            variant="filled"
          />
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
            renderInput={(params) => <TextField {...params} label="Workflows" margin="normal" />}
          />
          <TextField
            fullWidth
            label="Dictionary"
            helperText='Extra variables: key=value; key=value or a JSON object such as {"url": "https://..."}'
            margin="normal"
            onChange={update('lut')}
            value={cart.lut}
          />
        </DialogContent>
        <DialogActions>
          <FormControlLabel
            control={<Switch checked={keepOpen} onChange={(e) => setKeepOpen(e.target.checked)} />}
            label="Add more"
          />
          <Button onClick={() => setOpen(false)}>Cancel</Button>
          <Button
            color="secondary"
            disabled={!(cart.usrId || cart.orderId)}
            onClick={add}
            variant="contained"
          >
            Add
          </Button>
        </DialogActions>
      </Dialog>
    </>
  )
}
