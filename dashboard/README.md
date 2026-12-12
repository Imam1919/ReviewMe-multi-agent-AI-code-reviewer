# reviewbot dashboard

React + TypeScript + Vite + Tailwind CSS, with TanStack Query for data and Recharts for charts.
The FastAPI server serves the built files from `dist/`, so in normal use you only need:

```powershell
npm install
npm run build
```

Then open http://localhost:8000 with the server running.

## Working on the dashboard

```powershell
npm run dev      # http://localhost:5173, API calls are forwarded to the server on :8000
npm test         # unit tests (Vitest)
npm run lint     # oxlint
```

While using `npm run dev`, set `AFTER_LOGIN_URL=http://localhost:5173/` in the project's `.env`
so "Sign in with GitHub" brings you back to the dev server.

## Layout

```
src/
  lib/api.ts          typed API client (sends the X-Requested-With header the server requires)
  lib/format.ts       dates, durations, GitHub line links
  components/         Layout, tables, charts, severity tags, empty/error states
  pages/              Login, Overview, Repository (reviews/insights/settings), Review
```
