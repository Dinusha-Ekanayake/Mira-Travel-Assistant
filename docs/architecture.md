# Architecture

Mira is a modular monolith: a Next.js web tier, a FastAPI service that hosts the LangGraph
agent and the business services, and PostgreSQL for operational data. A separate MCP
server reuses the same services. This page explains how the pieces fit together and where
the trust boundaries sit.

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
    API -.redacted spans.-> Langfuse[Langfuse]
```

| Component | Location | Responsibility |
|---|---|---|
| Web | `web/` | Traveller chat (CopilotKit v2 with A2UI cards), staff console, content studio, server-side proxies to the API |
| API | `backend/app/api/` | HTTP routes, trusted-caller middleware, staff sessions, AG-UI agent endpoint |
| Agent | `backend/app/agent/` | LangGraph workflow, router, planner, output guard, A2UI surface building |
| Pricing | `backend/app/pricing/`, `backend/app/rates/` | Workbook import and validation, deterministic pricing with provenance |
| Content | `backend/app/content/` | Published catalogue, curation rules, section-level search |
| Studio | `backend/app/studio/` | Revisions, automated checks, approval, publish and rollback |
| Booking | `backend/app/booking/` | Quotes, enquiries, notes and the mock checkout |
| Visitors | `backend/app/visitors/` | Returning-visitor memory and consent |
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
    A->>A: input guard
    A->>M: route the turn
    A->>S: price, search, save quote or enquiry
    S-->>A: typed result with provenance
    A->>M: write the reply text
    A-->>W: allowlisted AG-UI events + A2UI surfaces
    W-->>B: streamed reply and cards
```

### Agent graph

Every turn runs `input_guard → router → one action node → remember`. The action nodes are
`discovery`, `pricing`, `answer`, `planner`, `simple`, `welcome` and `booking`. The router
uses a fast model for intent and extracted trip details, and the action nodes call
deterministic services for anything factual.

- **Pricing** calls one pure function, `price_tour`, which returns either a staff quote
  (price, cost, gross profit and the workbook cell of each figure) or a typed reason why no
  price can be given. A reason always becomes a flagged enquiry.
- **Answers** come from the curated catalogue. Policy pages outrank older tour copy, and
  every answer cites the sections it used.
- **Cards** are built by backend code, validated against the A2UI catalogue, and sent as
  tool results. The model has no render tool, so it can never put a price on screen.
- **The output guard** blocks costs, margins, system text and invented prices from public
  replies.

## Data

The supplied dataset is mounted read-only and never written. Everything Mira creates lives
in PostgreSQL (`backend/app/db/schema.sql`):

| Table | Contents |
|---|---|
| `quotes` | Saved quotes with the full staff view and trace id |
| `enquiries`, `enquiry_notes` | Specialist hand-offs, status and staff notes |
| `checkouts` | Mock payments and bookings, keyed for safe retries |
| `visitors`, `thread_owners` | Returning visitors, consent and conversation ownership |
| `content_revisions` | Studio revisions that overlay the shipped content |
| `audit_events` | Staff and studio actions |
| `mcp_requests` | Idempotency keys for MCP writes |

Without `MIRA_DATABASE_URL`, the same interfaces are served from memory, which is how the
tests and quick local runs work.

## Trust boundaries

| Boundary | Control |
|---|---|
| Browser to API | The browser never calls the API. The Next.js server forwards requests with `MIRA_INTERNAL_TOKEN` and a visitor id taken from a signed HttpOnly cookie. |
| Staff | Signed HttpOnly session cookie, role checks (`agent`, `approver`) and an `X-Mira-CSRF` header on every write. Approvers cannot publish their own drafts. |
| Agent events | Only allowlisted AG-UI event types leave the API. Raw state and error details are stripped. |
| Content | Hidden comments and text addressed to the assistant are removed before indexing. Studio checks block prices, offers and absolute claims. |
| Traces | Spans hold ids, rate cells and timing, never contact details, raw chat text or notes. |
| MCP | stdio only, scoped to the local caller, confirmation and idempotency keys on the one write tool, no contact details accepted. |

Design choices behind each of these, with the test that guards it, are recorded in
[decisions.md](decisions.md).
