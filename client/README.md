# nauto web UI

A React app for the nauto job service, with three pages in a sidebar (a top bar with a
menu on small screens) and light, dark and system colour modes:

- **Run**: build a table of users / order IDs and catalog workflows, then queue it (`Send`
  runs workflows per user, `Scan` finds or looks up orders). An emailed report is optional.
- **Tasks**: every task with its status and progress, and which worker is running what.
  A task's page shows its jobs, the selected job's browser live (refreshed every second),
  the log (step results, `nauto.log()`, `print()` and `logging` output, worker messages;
  filterable by job and level) and the results (each Python run's returned value, or its
  error; downloadable as CSV). The UI announces tasks that finish while it is open,
  optionally as desktop notifications.
- **Scripts**: write, check (as you type: syntax errors with their line, and the tasks a
  Python script defines with their inputs), save, duplicate, delete and run Python scripts
  (and JSON, XML or CSV workflows), with line numbers, Python-style indentation and a
  searchable reference of the Python API. Running a task asks for its inputs and,
  optionally, data rows (one parallel run per row). Editing needs `NAUTO_SCRIPTS_DIR` on
  the service; without it, scripts are read-only.

When the service has an access token (`NAUTO_API_TOKEN`), the UI asks for it first and
signs in with an HttpOnly session cookie; any `401` brings the sign-in screen back.

Views are addressed by the URL hash (`#/tasks/<id>`, `#/scripts/<id>`), so they can be
bookmarked and reloaded. Built with React 19, MUI 9 and Vite. Requires Node.js 22.12 or
later.

```bash
npm ci            # install exactly what package-lock.json pins
npm run dev       # dev server on http://127.0.0.1:5173, proxies /api to 127.0.0.1:5000
npm test          # Vitest + Testing Library (happy-dom)
npm run build     # production bundle in dist/
```

`nauto serve` serves the built bundle when `NAUTO_UI_DIR` points at `dist/` (the Docker
image does this automatically). See the repository README for the API it talks to, and
[docs/SCRIPTING.md](../docs/SCRIPTING.md) for writing scripts.
