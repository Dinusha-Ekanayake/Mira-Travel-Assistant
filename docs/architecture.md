# Architecture

Mira is a modular monolith: a Next.js web tier, a FastAPI service that hosts the LangGraph
agent and the business services, and PostgreSQL for operational data. A separate MCP
server reuses the same services. This page explains how the pieces fit together and where
the trust boundaries sit. The HTTP and MCP contracts are in [api.md](api.md).

## System context

```mermaid
flowchart LR
    Traveller((Traveller)) --> Web
    Staff((Staff)) --> Web
    Web["Next.js web\nchat + staff console"] -->|internal token,\nverified visitor id| API["FastAPI API\nLangGraph agent"]
    Client((MCP client)) -->|stdio| MCP["Mira MCP server"]
    API --> Services
    MCP --> Services
    Services["Domain services"] --> DB[(PostgreSQL)]
    Services --> Dataset[["Dataset, read-only"]]
    API -->|Anthropic-compatible API| Model((Claude))
    API -.optional, off by default.-> Jev((Jev over MCP))
    API -.redacted spans.-> Langfuse[Langfuse]
```

| Component | Location | Responsibility |
|---|---|---|
| Web | `web/` | Traveller chat (CopilotKit v2 with A2UI cards), staff console, content studio, server-side proxies to the API |
| API | `backend/app/api/` | HTTP routes, trusted-caller, limits and security-header middleware, staff sessions, AG-UI agent endpoint |
| Agent | `backend/app/agent/` | LangGraph workflow, input guard, router, planner, output guard, error recovery, A2UI surface building, optional Jev client |
| UI catalogue | `backend/app/ui/` | The eight A2UI card components, validated with Pydantic before they are sent |
| Model access | `backend/app/llm/` | Claude client with model routes, fallbacks and token metering |
| Pricing | `backend/app/pricing/`, `backend/app/rates/` | Workbook import and validation, deterministic pricing with provenance, demo-only overrides |
| Content | `backend/app/content/` | Published catalogue, curation rules, section-level search |
| Studio | `backend/app/studio/` | Revisions, automated checks, approval, publish and rollback |
| Booking | `backend/app/booking/` | Quotes, enquiries, notes, the mock checkout and the PostgreSQL schema guard |
| Visitors | `backend/app/visitors/` | Returning-visitor memory, consent and conversation ownership |
| Security | `backend/app/security/` | Signed tokens, staff accounts and sessions, rate limiting, per-request identity |
| MCP server | `backend/app/mira_mcp/` | `search_tours`, `get_quote` and `create_enquiry` tools over stdio |
| Observability | `backend/app/observability/` | Langfuse tracing with redaction |
| Evaluation | `backend/app/evals/` | Case runner, code checks, judge, calibration and reports |

## A chat turn

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as Next.js server
    participant A as API (LangGraph)
    participant S as Services
    participant M as Model
    B->>W: message (signed visitor cookie)
    W->>A: AG-UI run (internal token, visitor id)
    A->>A: limits, input guard
    A->>M: route the turn (fast model)
    A->>S: price, search, save quote or enquiry
    S-->>A: typed result with provenance
    A->>M: write a grounded answer (answer turns only)
    A->>A: output guard
    A-->>W: allowlisted AG-UI events + A2UI surfaces
    W-->>B: streamed reply and cards
```

The browser talks only to the Next.js server. Its CopilotKit runtime
(`web/src/app/api/copilotkit/[[...slug]]/route.ts`) creates one AG-UI `HttpAgent` per
request that calls `POST /agent` with the internal token and the verified visitor id.
The API's `PublicMiraAgent` (`app/agent/agui.py`) first checks that the conversation
belongs to this visitor, then runs the graph and passes on only allowlisted events.

### Agent graph

```mermaid
flowchart LR
    S([start]) --> G[input_guard]
    G -->|no new message| E([end])
    G --> R[router]
    R --> D[discovery]
    R --> P[pricing]
    R --> A[answer]
    R --> PL[planner]
    R --> SI[simple]
    R --> W[welcome]
    R --> BK[booking]
    R -->|router crashed| M
    D & P & A & PL & SI & W & BK --> M[remember]
    M --> E
```

Each turn runs the input guard, the router, at most one action node, and `remember`
(`app/agent/graph.py`).

| Node | What it does | Model call |
|---|---|---|
| `input_guard` | Ignores reruns with no new traveller message. Masks card numbers, emails and phone numbers. Answers prompt-injection attempts and typed card numbers with fixed replies. Loads what Mira knows about a returning visitor at the start of a new conversation. | None |
| `router` | Classifies the turn (greeting, info, quote, discover, custom trip, change details, book, off topic, unclear) and extracts trip details into a closed schema. Card clicks (A2UI actions) are mapped by code without a model call. | Fast model, default as fallback |
| `discovery` | Asks the single most useful missing question, with a `TravellerPicker` or tour cards. By the third question it always shows up to three published tours. Optionally asks Jev to break a tie. | None |
| `pricing` | Calls `price_tour`, saves the quote, shows a `PriceBreakdown` and up to two related tours. A no-price result becomes a flagged enquiry and a `HandoffNotice`. | None |
| `answer` | Retrieves published sections, asks the model for an answer with citation ids, keeps only valid citations, and shows `SourceCitation` and, for day plans, `ItineraryDay` cards. | Default model, or the complex route |
| `planner` | Custom trips and requests outside the catalogue. Ranks published tours by code and hands the request to a specialist. Never a price. | None |
| `simple` | Scripted replies: off topic, too long, guard refusals, a failed router call, a trip already priced, a retried turn. | None |
| `welcome` | Greets a returning visitor and re-checks their last quote against today's rates. | None |
| `booking` | Shows the `BookingForm` for a quote the visitor owns, or sends a question to the team. | None |
| `remember` | Saves the trip, the last quote and (with consent) browsing for the next visit. | None |

Facts come from deterministic services:

- **Pricing** calls one pure function, `price_tour`, which returns either a staff quote
  (price, cost, gross profit and the workbook cell of each figure) or a typed reason why
  no price can be given. A reason that needs a specialist always becomes a flagged
  enquiry. Only published tours are priced.
- **Answers** come from the curated catalogue. Policy pages outrank older tour copy, and
  every answer cites the sections it used. An answer without a valid citation is treated
  as unanswerable.
- **Cards** are built by backend code, validated against the A2UI catalogue, and sent as
  `show_ui` tool results. The model has no render tool, so it can never put a price on
  screen.
- **The output guard** (`app/agent/output_guard.py`) checks every model-written reply for
  amounts, percentages, internal terms and system-prompt echoes. The only amounts allowed
  are those quoted in a cited section. A failing reply is replaced by a safe one.

### Model routes

`app/llm/client.py` maps logical routes to models
([configuration](configuration.md#model-access)):

| Route | Model | Fallback |
|---|---|---|
| `fast` | `MIRA_MODEL_FAST` | Retried once on `default` |
| `default` | `MIRA_MODEL_DEFAULT` | None |
| `complex` | `default`, or `strong` when `MIRA_MODEL_COMPLEX_ROUTE=strong` | `strong` falls back to `default` |
| `strong` | `MIRA_MODEL_STRONG` (the eval judge) | None |

A refusal, timeout, API error or invalid output never raises into the graph. It becomes
an `LLMFailure`, and the node gives a scripted reply instead.

### State and the browser

The graph's input schema is `InputState` (messages only) and its output schema is
`PublicState` (messages only). The browser can send messages but can never set trip
details, quote references or routing flags. Those live in `MiraState`, written only by
graph nodes and saved by the LangGraph checkpointer.

### Error recovery

Every node that can fail is wrapped by `guarded()` (`app/agent/recovery.py`). When a node
raises an unexpected error:

1. The error type is logged and traced as a `node_error` span. Details never reach the
   browser.
2. Saves made through the quote store are journaled, so the quotes and enquiries the
   node saved before it failed are known. They are recorded as this message's effects.
3. The traveller sees a `StatusMessage` card (tone `error`, title "Something went wrong
   on our side") with a "Try again" button that sends the `retry` action. When a quote
   was saved, the card says it will be shown again.
4. `retry` re-runs the failed turn's input. Because its effects are recorded, a retry
   shows the saved quote again instead of saving a second one.

LangGraph's own control-flow signals pass through the guard. A failure outside the nodes
ends the run with a generic `RUN_ERROR` message, and the chat shows a "lost the
connection" notice.

## Data

The supplied dataset is mounted read-only and never written. Everything Mira creates lives
in PostgreSQL (`backend/app/db/schema.sql`):

| Table | Contents |
|---|---|
| `quotes` | Saved quotes with the full staff view and trace id |
| `enquiries`, `enquiry_notes` | Specialist hand-offs, status and staff notes |
| `checkouts` | Mock payments and bookings, keyed for safe retries, with one open payment per quote |
| `visitors` | Returning-visitor trip, last quote, consent and browsing history |
| `thread_owners` | Which visitor owns each conversation |
| `content_revisions` | Studio revisions that overlay the shipped content |
| `audit_events` | Enquiry status changes and studio actions |
| `mcp_requests` | Idempotency keys for MCP writes |
| `staff_sessions` | Server-side staff sessions |
| `schema_migrations` | The schema version applied to this database |

The LangGraph PostgreSQL checkpointer creates and migrates its own tables for
conversation state at startup.

At startup the API takes a PostgreSQL advisory lock, runs the checkpointer's setup,
applies `schema.sql` in one transaction and records `SCHEMA_VERSION` (currently 3) in
`schema_migrations`. A database already at a newer version stops startup with
`SchemaVersionError`. See [operations.md](operations.md#upgrades-and-schema-versions).

Without `MIRA_DATABASE_URL`, the same interfaces are served from memory, which is how the
tests and quick local runs work.

### Content overlay

The shipped Markdown pages are parsed and curated at startup. Published studio revisions
overlay them: `StudioService.rebuild()` builds a new catalogue from the shipped files
plus each live revision and swaps it in one step. Every API and MCP process polls the
live-revision set every 30 seconds and rebuilds when another process published, rolled
back or withdrew a page.

## Trust boundaries

| Boundary | Control |
|---|---|
| Browser to API | The browser never calls the API. The Next.js server forwards requests with `MIRA_INTERNAL_TOKEN` and a visitor id taken from a signed HttpOnly cookie. Only allowlisted request and response headers are forwarded. |
| Conversations | A thread belongs to the visitor that started it. Another visitor presenting the same thread id gets an error and nothing from the thread. |
| Staff | A signed HttpOnly, `SameSite=Strict` session cookie that names a server-side session, role checks (`agent`, `approver`) and an `X-Mira-CSRF` header on every write. Approvers cannot publish their own revisions. |
| Agent events | Only allowlisted AG-UI event types leave the API. Raw state copies are stripped and error details are replaced with a generic message. |
| Limits | Per-visitor and per-address rate limits on chat, checkout and consent, request size caps, and a sign-in limit per username and per address. |
| Content | Hidden comments and text addressed to the assistant are removed before indexing. Studio checks block prices, offers and absolute claims. |
| Traces | Spans hold ids, rate cells, counts and timing, never contact details, raw chat text or notes. |
| Responses | The API adds `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy`, and `no-store` on staff, checkout, visitor and readiness responses. The web server adds a CSP frame policy, `Permissions-Policy` and `no-store` on staff pages. |
| MCP | stdio only, scoped to the local caller, confirmation and idempotency keys on the one write tool, a write limit per caller, no contact details accepted. |

Design choices behind each of these, with the test that guards it, are recorded in
[decisions.md](decisions.md).
