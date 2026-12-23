# Mira web

The Next.js 16 app for Mira: the traveller chat at `/` and the staff console at `/staff`.
It renders the backend's A2UI cards with CopilotKit v2 and is the only thing that talks to
the API. The browser calls same-origin routes in this app, and the app's server forwards
them with the internal token and a verified visitor id. It needs Node.js 22.

For the full picture, see the [main README](../README.md) and
[docs/architecture.md](../docs/architecture.md).

## Run it

Start the API first (`make api` from the repository root), then from this folder:

```bash
npm ci --no-audit --no-fund
npm run dev        # http://localhost:3100
```

`npm run dev` loads the `.env` file at the repository root, so the web server shares
`MIRA_INTERNAL_TOKEN` and `MIRA_SESSION_SECRET` with the API. It also generates the brand
tokens first. `make web` from the repository root runs the same command.

| Setting | Default | Purpose |
|---|---|---|
| `MIRA_API_URL` | `http://127.0.0.1:8123` | Where the server forwards requests |
| `MIRA_API_TIMEOUT_MS` | `15000` | Time limit for each forwarded request |
| `MIRA_INTERNAL_TOKEN` | none | Proves to the API that a request came through this server |
| `MIRA_SESSION_SECRET` | none | Signs the visitor cookie |
| `MIRA_COOKIE_SECURE` | on when `NODE_ENV` is `production` | `true` or `false` sets the cookie's `Secure` flag either way |
| `MIRA_TRUST_PROXY` | off | Set `true` only behind your own proxy that appends the client address to `X-Forwarded-For` |

Every setting is described in [docs/configuration.md](../docs/configuration.md).

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Development server on port 3100 |
| `npm run build` | Production build (standalone output) |
| `npm run start` | Serves the production build on port 3100 with the standalone server, as the container does. Loads the root `.env` like `npm run dev` |
| `npm run tokens` | Writes `src/styles/brand.generated.css` from the dataset's brand pack |
| `npm run lint` | ESLint |
| `npm run typecheck` | `next typegen`, then `tsc --noEmit` |
| `npm test` | Unit tests in `tests/` with the built-in `node:test` runner |
| `npm run contract` | Checks the card catalogue against the shared contract fixture (`-- --write` rewrites it) |
| `npx playwright test` | Browser journeys in `e2e/` on desktop and mobile viewports |

The browser journeys drive the real agent, so they need the API, this app and a model key.
Install the browser once with `npx playwright install chromium`. See
[docs/testing.md](../docs/testing.md).

## Layout

| Path | Contents |
|---|---|
| `src/app/page.tsx` | Traveller chat page |
| `src/app/staff/page.tsx` | Staff console page |
| `src/app/api/copilotkit/` | CopilotKit runtime that streams the agent from the API |
| `src/app/api/checkout/`, `src/app/api/visitor/consent/` | Traveller routes forwarded to the API |
| `src/app/api/staff/[...path]/` | Staff and studio routes forwarded to the API |
| `src/mira/` | Chat, consent toggle and the A2UI card catalogue (`catalog/definitions.ts` holds the Zod schemas) |
| `src/staff/` | Staff console, enquiry detail, sign-in form and the content studio |
| `src/server/` | Server-only code: API forwarding and the signed visitor cookie |
| `src/proxy.ts` | Issues the signed visitor cookie when the traveller page loads |
| `next.config.ts` | Security headers, the content security policy and standalone output |
| `tests/` | Unit tests, including the catalogue contract |
| `e2e/` | Playwright journeys and accessibility scans |
| `scripts/` | The dev launcher, the brand token generator and the contract script |

The route details are in [docs/api.md](../docs/api.md#web-server-routes).

## Docker

The image is built from the repository root, because it reads the brand pack from the
dataset:

```bash
docker build -f web/Dockerfile .
```

It runs the standalone server on port 3100. See
[docs/deployment.md](../docs/deployment.md).

## Before you change Next.js code

This project uses Next.js 16, which changes several APIs from earlier versions. The guides
for the installed version ship in `node_modules/next/dist/docs/`.
