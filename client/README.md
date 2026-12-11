# nauto web UI

A small React app for the nauto job service: build a table of users / order IDs and
catalog workflows, then queue it (`Send` runs workflows per user, `Scan` finds or looks
up orders). Results are emailed by the worker; the UI shows the task ID.

Built with React 19, MUI 9 and Vite. Requires Node.js 22.12 or later.

```bash
npm ci            # install exactly what package-lock.json pins
npm run dev       # dev server on http://127.0.0.1:5173, proxies /api to 127.0.0.1:5000
npm test          # Vitest + Testing Library (happy-dom)
npm run build     # production bundle in dist/
```

`nauto serve` serves the built bundle when `NAUTO_UI_DIR` points at `dist/` (the Docker
image does this automatically). See the repository README for the API it talks to.
