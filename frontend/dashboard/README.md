# DFTPS dashboard

The operations console for the Distributed Financial Transaction Processing System:
React 19 + TypeScript, built with Vite, styled with Tailwind CSS 4, charts by Recharts,
icons by Lucide. It talks to one thing only, the API gateway, at the same origin.
What each page shows is described in the [root README](../../README.md#dashboard).

## Run it

With the stack up (`make up` at the repository root) and Node 22+:

```bash
npm ci
npm run dev            # http://localhost:5173, hot reload
```

Vite proxies `/v1` (the WebSocket included) and `/health` to the gateway at
`DFTPS_GATEWAY_URL`, default `http://localhost:8000`, so the browser sees one origin, as
it does behind nginx in the container.

| Script | Does |
|---|---|
| `npm run dev` | Development server with hot reload |
| `npm run typecheck` | `tsc --noEmit` |
| `npm test` | Vitest unit tests (`src/**/*.test.ts`) |
| `npm run build` | Typecheck, then a production build in `dist/` |
| `npm run e2e` | Playwright tests in `e2e/` against `DFTPS_DASHBOARD_URL` (default `http://localhost:3000`) |

The root Makefile wraps these: `make dashboard-dev`, `make dashboard-check`, `make e2e`.

## Layout

```
src/
├── main.tsx              React root, TanStack Query client, live feed provider
├── router.tsx            routes; every page is loaded lazily
├── index.css             design tokens: surfaces, inks, status and chart colors (dark only)
├── pages/                one file per page, plus AccountDetail and PaymentDetail
├── components/
│   ├── layout/           AppShell (top bar, sidebar, search) and the navigation
│   ├── ui/               Card, DataTable, Badge, StatTile, Drawer, form controls, empty and error states
│   ├── charts/           chart theme, shared chart parts and the charts pages reuse
│   ├── domain.tsx        AccountRef, Money, RiskScore: how the domain is drawn everywhere
│   ├── PaymentForm.tsx   transfer and deposit form (a fresh idempotency key per attempt)
│   ├── Journey.tsx       a payment's events across the services
│   └── Postings.tsx      a ledger transaction's debit and credit lines
└── lib/
    ├── api.ts            typed client for every gateway endpoint
    ├── types.ts          response types, mirroring the services' Pydantic schemas
    ├── queries.ts        TanStack Query hooks: cache keys, fallback polling
    ├── liveFeed.ts       WebSocket client: reconnect with backoff, which queries each stream makes stale
    ├── live.tsx          React side of the feed: invalidates queries, exposes status and events
    ├── pipeline.ts       folds events into per-payment stage timelines (Transfers page)
    ├── format.ts         money from integer minor units, numbers, dates, durations
    └── csv.ts, stats.ts, events.ts, hooks.ts, settings.ts
e2e/                      Playwright: navigation of every page, a transfer end to end, a decline
nginx/                    the container's server config and security headers
Dockerfile                Node 22 build, then unprivileged nginx on port 8080
```

## How data flows

Pages read through the hooks in `lib/queries.ts`. A WebSocket to `/v1/events/live` brings
every event on the bus; `lib/live.tsx` maps each event's stream to the cached queries it
makes stale and invalidates them (bursts are coalesced), so open pages refetch on their
own. Pages never patch state from a WebSocket message, so the REST API stays the only
source of what is on screen. If the socket is down, or live updates are turned off in
Settings, queries poll at the fallback interval instead.

Money arrives as integers in the currency's minor unit and is formatted only at the edge
(`formatMoney`), never converted to floating point for arithmetic.

## Container

In Compose the service is `dashboard` (`docker compose up dashboard` builds it), published
on `127.0.0.1:3000`, with the gateway at `DFTPS_GATEWAY_URL=http://api-gateway:8000`.
nginx re-resolves the gateway's name (`DFTPS_RESOLVER`, Docker's DNS by default), so a
restarted gateway is found again without restarting nginx. It serves:

| Path | |
|---|---|
| `/healthz` | The container's own health check |
| `/v1/events/live` | WebSocket upgrade to the gateway, kept open up to an hour |
| `/v1/`, `/health/` | Proxied to the gateway |
| `/assets/` | Hashed files, cached for a year |
| everything else | `index.html` (client-side routing), never cached |

The app's own files are served with the headers in `nginx/security-headers.conf`,
including a Content Security Policy that allows scripts, styles, fonts and connections
from the same origin only, and forbids framing.
