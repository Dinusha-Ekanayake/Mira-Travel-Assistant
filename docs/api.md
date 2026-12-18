# API reference

This page describes every HTTP route the FastAPI service exposes, the AG-UI agent
endpoint and the tools of the MCP server. It is written from the code in
`backend/app/api/`, `backend/app/agent/agui.py` and `backend/app/mira_mcp/`.

The API is not meant to be called from a browser. Only the Next.js server talks to it,
and it adds the headers described under [Authentication](#authentication). The browser
calls the Next.js routes listed under [Web server routes](#web-server-routes).

On this page:

- [Conventions](#conventions)
- [Authentication](#authentication)
- [Rate limits and size caps](#rate-limits-and-size-caps)
- [Health and readiness](#health-and-readiness)
- [Agent (AG-UI)](#agent-ag-ui)
- [Traveller routes](#traveller-routes)
- [Staff routes](#staff-routes)
- [Content studio routes](#content-studio-routes)
- [Web server routes](#web-server-routes)
- [MCP server](#mcp-server)

## Conventions

- The API listens on port `8123` (`make api`, the Docker image and Compose all use it).
- Request and response bodies are JSON, except the agent stream.
- Errors have the shape `{"detail": "..."}`. Validation errors (`422`) return a list of
  `{"type", "loc", "msg"}` objects under `detail`. The submitted values are never echoed
  back (`validation_error_handler` in `app/api/main.py`).
- Dates are ISO 8601 (`YYYY-MM-DD`), times are ISO 8601 with a time zone. Money in staff
  responses is an exact decimal string, for example `"315"` or `"30.16"`.
- There is no interactive documentation page (`docs_url` and `redoc_url` are off). The
  OpenAPI schema is served at `GET /openapi.json`, behind the same internal token as
  every other route.

### Response headers

Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and
`Referrer-Policy: no-referrer`. Responses under `/staff`, `/checkout`, `/visitor` and
`/ready` also carry `Cache-Control: no-store` (`SecurityHeadersMiddleware`).

## Authentication

Three layers apply, depending on the route.

| Layer | Header or cookie | Applies to | Failure |
|---|---|---|---|
| Internal token | `X-Mira-Internal: <MIRA_INTERNAL_TOKEN>` | Every route except `GET /health` and `GET /ready` | `403 {"detail": "forbidden"}` |
| Verified visitor | `X-Mira-Visitor: v-<20 to 64 characters>` | `/agent`, `/checkout`, `/visitor/consent` | `401 {"detail": "visitor required"}` on the traveller routes |
| Staff session | `mira_staff` cookie, plus `X-Mira-CSRF: 1` on every write | `/staff/...` | `401 {"detail": "sign in required"}`, `403 {"detail": "missing CSRF header"}` |

### Internal token

When `MIRA_INTERNAL_TOKEN` is set, `TrustedCallerMiddleware` compares `X-Mira-Internal`
with it in constant time and refuses the request with `403` when it is missing or wrong.
Only a request that carries the token may name a visitor (`X-Mira-Visitor`) or a client
address (`X-Mira-Client-Ip`). `X-Forwarded-For` is never read.

When the token is not set (tests and local runs without the web tier), the API answers
any caller, trusts no visitor header, and uses the TCP peer address as the client
address. It logs `MIRA_INTERNAL_TOKEN not set: API answers any local caller and trusts
no visitor header (dev only)` at startup. Production refuses to start without a token
(see [configuration](configuration.md#production-rules)).

### Visitor

The Next.js server keeps a signed visitor id in the HttpOnly `mira_visitor` cookie and
sends the verified id as `X-Mira-Visitor`. The id must match `^v-[A-Za-z0-9_-]{20,64}$`;
anything else is treated as no visitor. The API never stores the id itself, only a
one-way reference derived from it.

### Staff session

`POST /staff/login` sets the `mira_staff` cookie: HttpOnly, `SameSite=Strict`, path `/`,
`Secure` when `MIRA_COOKIE_SECURE=true`, valid for 8 hours. The cookie is a signed token
that names a server-side session. A request is signed in only when the signature is
valid and the session still exists for the same user, role and password. Signing out,
or changing a staff password and restarting the API, ends the session.

Every state-changing staff route, including login and logout, needs the header
`X-Mira-CSRF: 1`. A cross-site form cannot set it.

Two roles exist:

| Role | Username | Can |
|---|---|---|
| `agent` | `agent` | Work the enquiry queue, write and submit studio drafts |
| `approver` | `approver` | Everything `agent` can, plus approve, send back and roll back studio revisions |

An account exists only when its password is set (`MIRA_AGENT_PASSWORD`,
`MIRA_APPROVER_PASSWORD`).

## Rate limits and size caps

`RequestLimitsMiddleware` applies these limits to `POST` requests. Each limit is a token
bucket per verified visitor, and the same limit multiplied by
`MIRA_RATE_LIMIT_IP_MULTIPLIER` (default `3`) per client address when the address is
known. A request with neither shares one address-sized allowance with every other such
request.

| Route | Default limit | Setting | Message on `429` |
|---|---|---|---|
| `POST /agent` | 20 per 5 minutes and 200 per day | `MIRA_AGENT_TURNS_PER_5MIN`, `MIRA_AGENT_TURNS_PER_DAY` | `Too many messages. Please wait a little before sending another.` |
| `POST /checkout` | 10 per 10 minutes | `MIRA_CHECKOUT_ATTEMPTS_PER_10MIN` | `Too many booking attempts. Please wait a few minutes and try again.` |
| `POST /visitor/consent` | 20 per 10 minutes | `MIRA_CONSENT_CHANGES_PER_10MIN` | `Too many changes. Please wait a few minutes and try again.` |
| `POST /staff/login` | 5 failed attempts per username per 5 minutes, 10 per address per minute | not configurable | `too many attempts; try again later` |

A `429` carries `Retry-After` in whole seconds (at least 1). Only failed sign-ins count
toward the login limit, and a successful sign-in clears the count for that username.
After each failed sign-in the API also waits `MIRA_LOGIN_FAILURE_DELAY_SECONDS`
(default `0.25`).

Body size caps are checked on `Content-Length` and on the bytes actually received:

| Route | Default cap | Setting |
|---|---|---|
| `/agent` | 262,144 bytes | `MIRA_MAX_BODY_BYTES_AGENT` |
| `/staff/studio/...` | 524,288 bytes | `MIRA_MAX_BODY_BYTES_STUDIO` |
| Any other route | 16,384 bytes | `MIRA_MAX_BODY_BYTES` |

An oversized body gets `413 {"detail": "request body too large"}`. For `POST /agent`
two more checks run before the body is parsed: more than `MIRA_AGENT_MAX_MESSAGES`
(default 200) messages gives `413 {"detail": "conversation too long; please start a new
chat"}`, and a `threadId` longer than `MIRA_AGENT_MAX_THREAD_ID_CHARS` (default 128)
gives `422 {"detail": "threadId too long"}`.

All counters live in the memory of one API process. Each replica counts on its own.

## Health and readiness

| Method and path | Auth | Response |
|---|---|---|
| `GET /health` | None | `200 {"status": "ok"}`. Used by the Docker health check. |
| `GET /ready` | None for the short form | `200 {"status": "ready"}` without the internal token. With a valid `X-Mira-Internal` it adds `public_documents` (number of published pages), `durable_state` (`true` when PostgreSQL is in use) and `tracing` (`true` when Langfuse tracing is on). |
| `GET /agent/health` | Internal token | `200 {"status": "ok", "agent": {"name": "mira"}}`. Added by the AG-UI adapter. |

## Agent (AG-UI)

`POST /agent` runs one traveller turn and streams the result as AG-UI events
(`text/event-stream`). It is registered by `add_langgraph_fastapi_endpoint` from
`ag_ui_langgraph` and served by `PublicMiraAgent` (`app/agent/agui.py`).

| | |
|---|---|
| Auth | Internal token. A verified visitor is used as the conversation owner; without one, ownership falls back to a reference derived from the thread id. |
| Request body | An AG-UI `RunAgentInput`: `threadId`, `runId`, `messages`, `tools`, `context`, `state`, `forwardedProps`. Only `messages` reaches the graph: its input schema accepts messages and nothing else, so the browser cannot set trip details, quote references or routing flags. |
| Response | A server-sent event stream of AG-UI events. |
| Limits | See [Rate limits and size caps](#rate-limits-and-size-caps). |

The CopilotKit runtime in the Next.js server builds this request. You do not normally
call it yourself.

### Events

Only these event types leave the API. Every other type (including `RAW` and `CUSTOM`)
is dropped, and the `raw_event` field is removed from the ones that pass.

`RUN_STARTED`, `RUN_FINISHED`, `STEP_STARTED`, `STEP_FINISHED`, `TEXT_MESSAGE_START`,
`TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`, `TOOL_CALL_START`, `TOOL_CALL_ARGS`,
`TOOL_CALL_END`, `TOOL_CALL_RESULT`, `STATE_SNAPSHOT`, `MESSAGES_SNAPSHOT`,
`ACTIVITY_SNAPSHOT`, and `RUN_ERROR` with a fixed message.

Cards reach the browser as `show_ui` tool calls whose arguments carry an A2UI surface
(`surface`, `envelope`). The backend validates each surface against the catalogue in
`app/ui/catalog.py` before sending it. The eight components are `TourCard`,
`StatusMessage`, `TravellerPicker`, `PriceBreakdown`, `HandoffNotice`, `BookingForm`,
`ItineraryDay` and `SourceCitation`.

Buttons on cards send A2UI actions back as the next turn. The agent handles five action
names: `select_tour`, `submit_party`, `book_quote`, `send_enquiry` and `retry`.

### Errors in the stream

| Situation | What the stream carries |
|---|---|
| The thread id belongs to another visitor | One `RUN_ERROR` with `This conversation isn't available here. Please start a new chat.` and nothing from the thread. |
| A graph node raised an unexpected error | A normal finished run with a `StatusMessage` card (tone `error`, "Something went wrong on our side") and a "Try again" button that sends `retry`. See [error recovery](architecture.md#error-recovery). |
| The run failed outside the nodes | `RUN_ERROR` with `Something went wrong on our side. Please try again, or ask us to call you.` The details go to the API log and the trace only. |

## Traveller routes

These routes act for one visitor, so they need the internal token and a verified
visitor. Without a visitor they answer `401 {"detail": "visitor required"}`.

### `POST /checkout`

Mock booking and payment for a quote the visitor owns. No card data is collected: the
traveller picks a test outcome. Contact details arrive here directly from the booking
form, never through the chat, and are not logged or traced.

Request:

```json
{
  "quote_id": "Q-ABC123",
  "method": "test-approve",
  "idempotency_key": "0b8c6f3e-6b1f-4d1c-9d64-6a3f2a8e9c11",
  "contact": {"name": "Ana Silva", "email": "ana@example.com", "phone": "+94 77 123 4567"}
}
```

| Field | Rule |
|---|---|
| `quote_id` | `^Q-[A-Z0-9]{6,20}$` |
| `method` | `test-approve`, `test-decline` or `test-booking-fails` |
| `idempotency_key` | `^[A-Za-z0-9-]{16,64}$`. Reuse the same key to retry one attempt. |
| `contact.name` | 1 to 100 characters |
| `contact.email` | Up to 254 characters, must look like an email address; stored in lower case |
| `contact.phone` | Optional, up to 20 characters, digits with `+`, spaces, brackets or dashes |

Unknown fields are refused (`422`).

Response (`200`):

```json
{
  "status": "confirmed",
  "message": "You're booked. Your reference is B-....",
  "retry_allowed": false,
  "booking_ref": "B-...",
  "new_quote_id": null
}
```

| `status` | Meaning | `retry_allowed` |
|---|---|---|
| `confirmed` | Paid and booked. `booking_ref` is set. The quote's enquiry is marked `won` with a note. | `false` |
| `declined` | The test card was declined. Nothing was taken. Retry with a new key. | `true` |
| `booking_failed` | Paid, but the booking step failed. A flagged enquiry is opened. Retry with the same key: only the booking step runs again, never the payment. | `true` |
| `price_changed` | Today's rates give a different price or deposit. A new quote is saved and its id is in `new_quote_id`. | `false` |
| `unavailable` | The quote can no longer be priced, or its tour is no longer published. A flagged enquiry is opened. | `false` |
| `not_found` | The quote does not exist, belongs to someone else, or the key was used for another quote. | `false` |

A quote has at most one open payment. A second request with any key resumes that
attempt instead of charging again, and a quote that is already booked returns the same
confirmation.

### `GET /visitor/consent` and `POST /visitor/consent`

Whether this visitor allows Mira to use the tours they viewed for suggestions.

- `GET` returns `{"consent": true|false}`. An unknown visitor has not opted in.
- `POST` with `{"consent": true|false}` saves the choice and returns it. Turning consent
  off deletes the stored browsing history.

## Staff routes

All routes are under `/staff`, need the internal token, and need a staff session unless
noted. Writes need `X-Mira-CSRF: 1`.

| Method and path | Role | Body | Response |
|---|---|---|---|
| `POST /staff/login` | none (CSRF header needed) | `{"username": 1-40 chars, "password": 1-200 chars}` | `200 {"username", "role"}` and the session cookie. `401 wrong username or password`. `429` when limited. |
| `POST /staff/logout` | none (CSRF header needed) | none | `204`. Revokes the server-side session and clears the cookie. |
| `GET /staff/me` | any | | `200 {"username", "role"}` |
| `GET /staff/enquiries` | any | Query: `status` (optional), `limit` 1 to 500 (default 100) | `200` list of enquiries |
| `GET /staff/enquiries/{enquiry_id}` | any | | `200 {"enquiry": ..., "quote": ... or null}`. `404 not found`. |
| `POST /staff/enquiries/{enquiry_id}/notes` | any | `{"body": 1-2000 chars}` (whitespace is trimmed first) | `200` the updated enquiry. `404 not found`. |
| `POST /staff/enquiries/{enquiry_id}/status` | any | `{"status": "new"|"contacted"|"quoted"|"won"|"lost"}` | `200` the updated enquiry. `404 not found`. |

An enquiry has these fields:

| Field | Type | Notes |
|---|---|---|
| `enquiry_id` | string | `E-...` |
| `kind` | string | `quote` (opened with every saved quote), `no_price`, `custom_trip`, `not_in_catalogue`, `booking_help` or `question` |
| `reason` | string | Why it was opened, for example `quote_given`, a no-price reason such as `rate_conflict`, `booking_failed_after_payment` or `mcp_enquiry` |
| `staff_flag` | boolean | `true` when a specialist must act |
| `status` | string | `new`, `contacted`, `quoted`, `won` or `lost` |
| `summary` | object | Trip details. Contact details are not included. |
| `quote_id` | string or null | The linked quote |
| `trace_url` | string or null | Langfuse link when tracing is on |
| `created_at` | datetime | |
| `notes` | list | `{"author", "body", "created_at"}` |

The quote in the enquiry detail is the staff view: `quote_id`, `tour_id`, `tour_name`,
`start_date`, `price_usd`, `deposit_usd`, `cost_usd`, `gross_profit_pct`, `vehicle`,
`lines` (each with `description`, `quantity`, `unit_amount`, `currency`, `amount` and
`source`, the workbook cell), `settings` (the pricing settings used) and `trace_url`.
This is the only place cost and margin are exposed.

## Content studio routes

All routes are under `/staff/studio`, need a staff session, and writes need
`X-Mira-CSRF: 1`. Document ids match `^[TDP]\d{2,3}$` (tour, destination, policy) and
revision ids match `^R-[0-9A-F]{10}$`; other values get `422`. Markdown is 1 to 50,000
characters.

| Method and path | Role | Body | Response |
|---|---|---|---|
| `GET /staff/studio/documents` | any | | `200` list of `{"doc_id", "title", "type", "is_public", "live_version", "exclusion_reason"}` |
| `GET /staff/studio/documents/{doc_id}` | any | | `200 {"doc_id", "has_shipped_file", "markdown", "history", "events"}`: the live source, every revision and the audit trail |
| `GET /staff/studio/revisions` | any | | `200` the 100 most recent revisions |
| `GET /staff/studio/revisions/{revision_id}` | any | | `200` the revision plus `markdown`, `diff` (unified diff against the live page) and `preview` (the parsed page Mira would cite, or `null`) |
| `POST /staff/studio/revisions` | any | `{"doc_id": optional, "markdown"}` | `201` a new draft. Without `doc_id` it creates a new page, taking the id from the front matter. |
| `PUT /staff/studio/revisions/{revision_id}` | author | `{"markdown"}` | `200` the draft, re-checked |
| `POST /staff/studio/revisions/{revision_id}/submit` | author | none | `200` status `in_review` |
| `POST /staff/studio/revisions/{revision_id}/approve` | approver, not the author | `{"note": optional, 1-1000 chars}` | `200` status `published`. The catalogue is rebuilt at once. |
| `POST /staff/studio/revisions/{revision_id}/reject` | approver | `{"note": 1-1000 chars}` | `200` status `rejected` |
| `POST /staff/studio/documents/{doc_id}/rollback` | approver | `{"to_revision_id": optional}` | `200`. With an earlier `superseded` revision id, republishes a copy of it. With `null`, takes the studio version down: the shipped file is served again, or a page created in the studio is withdrawn. |

A revision has `revision_id`, `doc_id`, `version`, `status` (`draft`, `in_review`,
`published`, `superseded`, `rejected`), `created_by`, `created_at`, `reviewed_by`,
`reviewed_at`, `review_note`, `restored_from`, `blocked` and `findings`. Each finding is
`{"code", "severity", "message"}` with severity `block` (stops submit and publish) or
`warn` (shown to staff only). The [user guide](user-guide.md#check-results) lists every
code.

Studio errors:

| Status | When |
|---|---|
| `403` | Not the author of the draft, not an approver, or approving your own revision |
| `404` | Unknown document or revision |
| `409` | Wrong state (for example approving a draft), a concurrent save, or the live page changed since the draft was started |
| `422` | Blocking findings. The body adds `findings` with the full list. |

## Web server routes

The browser calls these Next.js routes on port `3100`. Each one adds the internal token
and the verified visitor before calling the API.

| Browser route | Methods | Forwards to | Notes |
|---|---|---|---|
| `/api/copilotkit/...` | `GET`, `POST`, `PATCH`, `DELETE` | `POST /agent` | CopilotKit runtime. Creates a visitor cookie when there is none. Each thread is tied to the visitor that created it. |
| `/api/checkout` | `POST` | `POST /checkout` | Without a valid visitor cookie it answers `200` with `status: "not_found"` and sets a new cookie. |
| `/api/visitor/consent` | `GET`, `POST` | `/visitor/consent` | `GET` without a cookie answers `{"consent": false}` and sets no cookie. |
| `/api/staff/...` | `GET`, `POST`, `PUT` | `/staff/...` | At most 4 path segments of `[A-Za-z0-9-]`, otherwise `404`. A query string is passed on only when it is short and plain. Responses are `no-store`. |

The forwarding helper (`web/src/server/api.ts`) sends only the `content-type`, `cookie`
and `x-mira-csrf` request headers, and returns only `content-type`, `set-cookie`,
`cache-control` and `retry-after`. It caps forwarded bodies at 64 KB (`413`) and waits
`MIRA_API_TIMEOUT_MS` (default 15 seconds) for the API. When the API does not answer in
time it returns `504`, and when it cannot be reached it returns `503`. The chat stream is
not subject to this timeout.

## MCP server

The MCP server exposes the same catalogue, pricing and enquiry services to MCP clients.
It runs over stdio only:

```bash
cd backend && uv run python -m app.mira_mcp
make mcp     # the same server inside MCP Inspector
```

All logging goes to stderr, because stdout carries the protocol. With
`MIRA_DATABASE_URL` set, quotes and enquiries are saved where staff see them, and the
server serves approved studio revisions and follows later publishes. Without it,
everything stays in the process.

The caller is the local operating-system user, recorded as the principal `local`. It
scopes quote ownership and idempotency keys. No tool accepts names, email addresses or
phone numbers.

### `search_tours`

Read-only. Finds published tours.

| Argument | Type | Rule |
|---|---|---|
| `query` | string | 1 to 200 characters |
| `limit` | integer | 1 to 10, default 5 |

Returns `{"tours": [...], "note": ...}`. Each tour has `tour_id`, `title`, `category`,
`duration`, `summary` (the overview, cut at 280 characters) and up to three `citations`
(`source_id`, `title`, `section`). No prices are returned.

### `get_quote`

Prices a published tour with the same function the website uses and saves the quote for
staff.

| Argument | Type | Rule |
|---|---|---|
| `tour_id` | string | `^T\d{2,3}$`, a published tour |
| `start_date` | date | `YYYY-MM-DD` |
| `adults` | integer | 0 to 40 (travellers aged 18 or over) |
| `child_ages` | list of integers | Optional, up to 20 ages from 0 to 17 |

Returns a result with `status`:

| `status` | Fields set |
|---|---|
| `quoted` | `quote_id`, `tour_name`, `start_date`, `end_date`, `travellers`, `price_usd`, `deposit_usd`, `balance_usd`, `balance_due_date`, `payment_terms` (`full` or `deposit`), `currency` `USD` |
| `needs_input` | `message` saying what is missing, for example a future start date |
| `specialist` | `message` and `enquiry_reference`. A flagged enquiry was opened. |

### `create_enquiry`

Asks a specialist to follow up.

| Argument | Type | Rule |
|---|---|---|
| `confirm` | boolean | Must be `true`, and only after the traveller agreed |
| `idempotency_key` | string | 8 to 80 letters, digits, `-` or `_`. Reuse it only to retry. |
| `quote_id` | string | Optional. A quote this client created with `get_quote`. |
| `tour_id`, `start_date`, `adults`, `child_ages` | | Optional. Give `tour_id`, `start_date` and `adults` together. |
| `note` | string | Optional, up to 500 characters, with no email address or phone number |

Give either `quote_id` or the trip details, not both. Returns
`{"status": "received", "enquiry_reference", "message", "replayed"}`. A retry with the
same key and the same arguments returns the first result with `replayed: true`. The same
key with different arguments is refused.

### Limits and errors

`get_quote` and `create_enquiry` together may save at most 30 records per client in 10
minutes (`Too many quotes or enquiries from this client. Try again in a few minutes.`).
Replays do not count. Caller mistakes come back as MCP tool errors with a plain message,
for example `T15 is not a published tour. Use search_tours.` or
`This idempotency key was used for a different request.`
