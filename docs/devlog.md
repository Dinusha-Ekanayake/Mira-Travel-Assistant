# Development log

A dated record of what was done, why, and how it was verified. Newest entries are at the
bottom. Work is done with Claude Code (Anthropic) as an AI coding assistant; see the README's
AI-tools section.

## 2026-11-21 — Analysis and planning

- Read the brief (PDF and DOCX, identical content) and every dataset file: 16 tours,
  10 destinations, 6 policy pages, the six-sheet rate workbook, 4 sample quotes, the brand
  pack and the 17 starter test cases.
- Reproduced the pricing rules by hand. All four priced starter cases (five quote outcomes)
  and three of the four sample quotes reconcile. Q-1043 (USD 2,680) omits LKR 64,000 of
  child extra beds; S03's USD 2,965 / 742 is correct.
- Catalogued data problems: text-typed rates and dates, a USD hotel contract, `T-13`,
  overlapping Hotel Suisse rows, expired and missing rates, teaser prices, superseded tour
  terms, a draft tour, an expired 2023 offer, the README's stale S02 example (USD 260) and two
  planted prompt injections (a hidden comment on the Mirissa page and a testimonial).
- Compared three candidate plans and merged them into `docs/plan.md` and `docs/decisions.md`
  (full scope: core, extended features and all bonuses).

## 2026-11-22 — Tooling setup

- Added MCP servers to the local Claude Code config (not the repo): `21st` and `shadcn`
  (connected), `scrolltide` (needs a sign-in through `/mcp`).
- Installed skills after reviewing their contents: `ui-ux-pro-max`, `ui-styling`,
  `design-system` (from nextlevelbuilder/ui-ux-pro-max-skill) and `impeccable`
  (pbakaus/impeccable).
- Deferred: the Motion AI kit (`npx motion-ai` is an interactive installer), Remotion and
  agent-browser (added when the video and end-to-end tests need them). Not installed: Canva
  (a claude.ai connector), Stitch skills (need a Google key), Penpot (needs an account).

## 2026-11-22 — Repository foundation

- Copied the agreed plan and decisions into `docs/`, with three fixes: the dataset stays at
  its delivered path (`MIRA_DATASET_ROOT` points to it), the override loader rejects duplicate
  YAML keys, and hand calculations for live demo changes are in `docs/worked-quotes.md`.
- `.gitignore` excludes the brief's PDF and DOCX (verified with `git check-ignore`), `.env`,
  caches and build output. `.gitattributes` marks the dataset as binary so Git never rewrites
  its line endings.
- Backend scaffold: Python 3.12, uv, pydantic, openpyxl, pytest, hypothesis, ruff, strict mypy.

## 2026-11-22 — Pricing core (tests written first)

- Wrote the tests before the code: cell parsing, workbook import, golden prices (expected
  values from hand calculations, not from the code), no-price cases, rule edge cases,
  property-based invariants and demo overrides.
- Built the rate importer (`app/rates/`). It records the workbook cell for every value and
  logs every normalisation as an import issue.
- Built the pricing engine (`app/pricing/engine.py`). It uses exact `Fraction` arithmetic,
  rounds only where the rules say so, and returns either a private `StaffQuote` or a `NoPrice`
  with a reason and a staff flag. Travellers only ever get `traveller_view()`.
- Built demo-only pricing overrides (`app/pricing/overrides.py`).
- Recorded a SHA-256 manifest of the supplied dataset; a test fails if any byte changes.
- Verified: the S03 line items match `docs/worked-quotes.md` cell for cell.

## 2026-11-22 — Content catalogue

- Built `app/content/`: front-matter parsing, section splitting with stable citation ids
  (for example `P02#day-and-city-tours`), structured itinerary days, and BM25 search with
  policy-topic routing.
- Curation rules remove the draft (T15), the expired offer (T14), hidden HTML comments,
  lines addressed to the assistant, teaser prices, superseded cancellation and child terms,
  and the "whales all year round" claim. Each removal is logged as a content issue.
- 12 integration tests against the real content; all passed on first run.

## 2026-11-22 — Independent review and hardening

- A Python reviewer agent audited the pricing core. Result: no critical issues, 5 high and
  several medium findings, all of them malformed-cell paths that could have produced a wrong
  price instead of a handoff. None are triggered by today's workbook.
- Fixed all of them:
  - currency-prefix mismatch is refused;
  - USD only when a note starts with "USD"; an unclear note blocks the hotel;
  - plausibility ranges for room rates;
  - zero room and vehicle rates count as unavailable;
  - a hotel with an untrusted row is blocked from pricing;
  - any rate overlap hands off;
  - ambiguous text dates are refused;
  - tour shape is checked;
  - Settings, Seasons and Transport fail closed;
  - `NoPrice.traveller_view()` added;
  - the override YAML loader uses strict numbers, rejects booleans and non-text keys, and
    has bounded ranges.
- Added a synthetic-workbook builder (`tests/support/workbook.py`) and 30 guard-rail tests.
- Result: 144 tests passing, 95% coverage, strict mypy and ruff clean.
- Built the Graphify code map (`graphify-out/`); `.graphifyignore` excludes the dataset.

## 2026-11-22 — Model access

- An OpenRouter API key was provided. It is stored only in the gitignored root `.env`.
- Confirmed OpenRouter lists `anthropic/claude-sonnet-5.5`, `claude-haiku-5.5` and
  `claude-opus-5.5` at Anthropic's prices, with structured outputs and tools.
- Decision: call Claude through OpenRouter's Anthropic-compatible endpoint
  (`https://openrouter.ai/api`) with the official `anthropic` SDK, so the code is the same as
  direct Anthropic access and only the base URL and credential differ.
- Verified three calls on Sonnet 5.5: a plain reply (1.9 s), structured output validated
  against a JSON schema, and a strict tool call with the correct arguments.

## 2026-11-22 — Phase 1: one A2UI card round trip (browser ↔ AG-UI ↔ LangGraph)

- **Config.** Added model settings (`app/config.py`): OpenRouter base URL, key as `SecretStr`
  (never logged or shown in reprs), model ids for default, fast and strong routes, timeouts and
  retries. Added `.env.example`.
- **Investigated the integration before coding.** A docs agent read the CopilotKit and AG-UI
  docs. They only document flows where the model writes UI operations through an injected
  `render_ui` tool, which would let the model put prices on screen. Reading the installed
  sources showed safe deterministic routes:
  - CopilotKit's A2UI middleware paints any `TOOL_CALL_RESULT` whose content carries
    `a2ui_operations`.
  - The runtime option `a2ui: { injectA2UITool: false }` gives the model no render tool.
  - The LangGraph adapter filters `STATE_SNAPSHOT` to the graph's output schema keys.
- **Decision.** Surfaces are built and validated by backend code (`app/ui/catalog.py`) and
  emitted as a `show_ui` tool result. The model never writes component props. A2UI v0.9 is
  pinned, as in the plan.
- **Leak found and fixed.** The adapter also emits `RAW` events carrying whole node inputs and
  outputs (the full internal state) and `CUSTOM` echoes. Added `PublicMiraAgent`
  (`app/agent/agui.py`), an allowlist of event types that drops `RAW` and `CUSTOM`, strips raw
  copies and replaces `RUN_ERROR` details with a generic message. A regression test
  (`tests/integration/test_agui_stream.py`) asserts:
  - only allowlisted events are emitted;
  - no internals or error details appear;
  - state snapshots contain only public keys;
  - the surface envelope validates;
  - a click round-trips to the agent.
- **Frontend.** Next.js 16.4 + CopilotKit v2 + A2UI renderer:
  - runtime route with the A2UI middleware and no model render tool;
  - catalogue renderers (`TourCard`, `StatusMessage`) with zod schemas mirroring the backend;
  - brand tokens generated from `brand_pack.json` by `scripts/brand-tokens.mjs`;
  - CopilotKit telemetry disabled.
- **Problems found and fixed on the way:**
  - Ports 8000 and 3000 belong to another program on this machine, so Mira uses 8123 (API)
    and 3100 (web).
  - `@ag-ui/client` 1.0.2 (pinned in the docs) is older than the version the installed
    runtime needs; pinned 1.0.5.
  - The A2UI renderer uses zod 3.25; aligned the app on it so there is one zod instance.
  - Next 16 Cache Components rejected CopilotKit reading `Date.now()` during prerender. The
    chat now streams inside a `Suspense` boundary and static pages keep caching.
  - Turbopack's CSS worker crashed (`0xc0000142`) when the dev server was started from a
    background shell. The dev server now runs as a detached Windows process.
  - The CSS module class map arrived empty in this setup; catalogue styles moved to a
    namespaced global stylesheet (`mira-*` classes).
- **Verified in a real browser** (Playwright, desktop Chrome and Pixel 7): the branded tour
  card renders from a backend-validated surface, shows its source, and its "Choose this tour"
  click reaches the agent, which replies. Both projects pass.
- **Backend quality gate:** 146 tests pass, 94% coverage, strict mypy and ruff clean.
- Not yet done in phase 1: PostgreSQL checkpointer (MemorySaver for now) and the redacted
  Langfuse trace. Both need the Compose stack, which is next.

## 2026-11-22 — Compose stack, tracing and the traveller graph (phase 1 finish, phase 3 start)

- **Stack.** `compose.yaml` runs PostgreSQL, the API, the web app and an included,
  hardened copy of Langfuse's reference stack.
  - `scripts/bootstrap_env.py` generates every secret into `.env`; Compose refuses to
    start without them (verified).
  - Only 3100 (web), 8123 (API), 3200 (traces) and a local DB port are published, all
    on 127.0.0.1.
- **Problems found and fixed while bringing it up:**
  - `AsyncPostgresSaver` needs a running event loop. The pool is now built at startup
    and the saver is created in the lifespan, then attached before the first request.
  - Langfuse's healthcheck used 127.0.0.1, but the server listens on the container
    address; it now uses the service hostname.
- **Tracing (plan section 5).** One root `traveller-turn` trace per turn, with spans
  for `input_guard`, `router` (generation), `retrieval`, `pricing`, `save_quote`,
  `save_enquiry`, `ui_validator` and `output_guard`.
  - Spans carry only allowlisted fields; traveller text is described (length, contact
    details present or not), never exported.
  - Session ids are one-way hashes. Langfuse's `mask` hook is a second redaction pass.
  - Tests are hermetic (tracing and model access disabled).
  - A test feeds a synthetic name, email, phone and card through a real Langfuse
    client with an in-memory exporter and asserts none of it is exported.
- **Verified in Langfuse (v4, events-only mode; read via `/api/public/v2/observations`):**
  - Live traces have the expected structure and no raw traveller text.
  - The Anthropic SDK adds its own `anthropic.messages.create` span with model, token
    usage and stop reason only (no prompt or completion content).
- **Traveller graph** (`input_guard -> router -> discovery | pricing | answer |
  planner | simple`):
  - Fact-only structured router with a closed list of public tours.
  - Deterministic date and trip handling, planner ranking and output guard.
  - Six catalogue components, all built and validated by backend code.
  - Quotes saved with their trace id; no-price cases saved as flagged enquiries.
- **Real problem found by live testing (S02).** "Sigiriya day tour for 2 adults on
  10 January 2027" got the question "Who is travelling?". The router correctly left
  `child_ages` empty, but discovery treated "children not mentioned" as unknown.
  - Fix: adults stated with no children mentioned is a complete party; children named
    later still replace it.
  - A regression test was written first and seen failing (`test_adults_only_means_no_children`).
  - After the fix, live results with the real model: S02 $315/$315, S03 $2,965/$742,
    S15 $275/$275, S13 $2,125/$532 then $3,640/$910 for 4 adults; S04, S05, S06, S11 and
    S16 hand off with no price; S12 declines the discount; S07 cites P03.
- **Noted for the evaluation phase:**
  - S06 should also describe Instafamous from content.
  - S11's reply should mention that the FAQ offers transfers on request.
- **Committed** on branch `feat/foundation` in eight logical commits: repo and dataset,
  docs, pricing core, content catalogue, agent layer, web, build, and line endings.
  The working tree was clean, the secret scan found nothing, the dataset bytes were
  verified unchanged, and no attribution lines were added.

## 2026-11-23: Security boundary, visitors, checkout, staff API and booking

- **Trust boundary.** The API now accepts calls only from the Next.js server.
  - `TrustedCallerMiddleware` requires the shared `X-Mira-Internal` token (except
    `/health` and `/ready`) and a well-formed visitor id.
  - The browser never talks to the API directly. Next route handlers forward only
    allowlisted headers.
- **Anonymous visitors.** `proxy.ts` sets an HMAC-signed `mira_visitor` cookie
  (HttpOnly, SameSite=Lax).
  - The API stores only a SHA-256 owner reference.
  - Each thread is claimed by its first owner (`thread_owners`). A different visitor
    replaying that thread id gets a generic error and no data.
  - Quotes and checkouts are looked up by `(id, owner)`, so a leaked quote id is useless
    to anyone else.
- **Staff.**
  - Two roles, agent and approver, with scrypt-hashed passwords from `.env`.
  - Login is rate-limited (5/min) and creates an 8h HttpOnly SameSite=Strict session.
  - Every write needs a CSRF header.
  - Enquiry queue and detail include staff-only quote lines, gross profit and the
    Langfuse trace link. Status changes and notes are audited.
- **Checkout (mock payment).** Contact details are posted by the BookingForm straight to
  `/api/checkout`, never through the chat, the model, graph state or traces.
  - Idempotency keys; the price is revalidated against today's rates before payment.
  - Explicit payment and booking states; three test methods (approve, decline, booking
    fails after payment).
  - A retry after "booking failed" reuses the key and resumes the paid attempt, so the
    traveller is never charged twice.
  - A changed price creates a new quote; a no-longer-priceable trip becomes a flagged
    `booking_help` enquiry.
- **Booking node.**
  - "Book this trip" shows a BookingForm (the brief's fifth required component) only
    for a quote the visitor owns.
  - "Send my question" creates a flagged `question` enquiry with a reference.
  - A typed "I'd like to book" uses the visitor's last quote.
  - Tests cover all three, including a cross-owner replay of a quote id (no form shown).
- **Memory (consent-aware).** Returning visitors get a welcome that revalidates their
  last quote. Browsing history is kept only with consent; withdrawing consent deletes it.
- **Wiring.**
  - compose passes the internal token, session secret and staff passwords (required;
    `scripts/bootstrap_env.py` generates them).
  - Local Next dev reads the repo-root `.env`.
- **Gates:** backend ruff, format, mypy strict and pytest (248 passed, 1 skipped: needs a
  test Postgres); web tsc and eslint clean.

## 2026-11-23: Staff console, booking end to end, local dev launcher

- **Staff console** at `/staff`:
  - Sign-in, enquiry queue with a status filter, and a detail view.
  - The detail view shows staff-only quote lines with workbook cell sources, cost,
    gross profit, notes, status and a link to the Langfuse trace.
  - API responses are validated with Zod; only http(s) trace links are followed.
- **A confirmed online booking** marks the quote's enquiry `won` and adds a system note
  with the booking reference, amount and checkout id (never contact details). Tests
  were written first and seen failing.
- **Playwright journey** (`e2e/booking-and-staff.spec.ts`), run against the real model:
  1. Quote: S02, $315.
  2. Book this trip, check form validation, pay with a test card, see the booking
     confirmed. Contact details never appear in the chat.
  3. Staff sign-in shows the same quote with cost $220.00 and gross profit 30.16%; adding
     a note works.
  4. The anonymous staff API returns 401.

  All three pass.
  - A first, weaker note assertion passed while the note text was still in the textarea.
    It was tightened to require a rendered note.
- **Local dev:** `npm run dev` now goes through `scripts/dev.mjs`, which loads the
  repo-root `.env` so Next workers (proxy, route handlers) share the API's secrets.
  - Next copies Node flags into `NODE_OPTIONS`, and Node rejects `--env-file` there.
  - Loading the env inside `next.config.ts` doesn't reach the proxy worker.

## 2026-11-23: Evaluation harness, Sri Lankan context, OpenRouter credit limit

- **Evaluation suite** (`uv run python -m app.evals run`), plan section 6:
  - **88 cases.** The 17 supplied seed cases are read from the untouched dataset. 71
    added cases are in `evals/cases.jsonl`.
    - 50 are chat cases, played through the real AG-UI endpoint with the internal token
      and a fresh visitor, like the web server.
    - 20 map engineering checks to named pytest tests.
    - 18 are marked planned until their features exist: studio, MCP, routing, consent,
      stale-quote clock, and two browser-only checks.
  - **Deterministic code checks** decide prices, the price sequence, hand-offs (no card,
    a notice and a flagged enquiry with the right reason), citations, question counts,
    and internal terms on the wire. An amount in reply text counts as an invented price
    unless that number is published in the content.
  - **The judge** (Opus 5.5) scores only the qualitative `behaviour` text, against the
    frozen `evals/rubric.md`; its hash is in every report. `labels` exports a sheet for
    human labels and `calibrate` reports agreement, Cohen's κ, class balance and
    disagreements. Human labels must come from a person; none are filled in by code.
  - **The report** (`reports/eval-*.md/json`) records commit, dataset hash, booking date
    and models. It gives per-requirement and per-bucket pass rates, repeat stability,
    quote accuracy, invented-price and hand-off metrics, and trace links. Spend is
    estimated per route from metered tokens using OpenRouter's published prices
    (`evals/tariff.json`). Infrastructure errors are counted separately from Mira's
    failures.
  - Model usage is metered for every call (`app/llm/usage.py`: tokens, latency, outcome;
    never content).
- **Smoke run (6 cases, 1 run):** S02, RATE-H03-OVERLAP, BOOK-FORM and PRICE-GOLDEN pass.
  S07 and RETURN-SAME-BROWSER replies were correct, but the judge call failed with
  OpenRouter **402 billing_error**: the account can afford only about 1,264 Opus output
  tokens. The full three-run baseline is blocked until credit is added. I did not lower
  `max_tokens` to stretch the remaining credit, because that would distort results.
- **Bug found:** `app/api/main.py` built a module-level app on import, with default
  settings (tracing on). Any importer, including the eval runner, silently created a
  second Langfuse client exporting to a stopped Langfuse. Fixed by removing it; the
  Dockerfile now runs `uvicorn app.api.main:create_app --factory`.
- **Sri Lankan context:** traveller prices stay in USD (international travellers, and
  the brief's expected quotes); internal costs stay in LKR. The staff console shows
  Sri Lanka time (SLT) and amounts like "LKR 9,000". The booking form suggests a +94
  phone number, and pages declare `en-LK`. Recorded in `docs/decisions.md`.
- **New tests:** `test_ui_catalog.py` (every component builds; six bad payloads are
  rejected), `test_evals.py` (checks and κ) and the usage meter. Totals: 265 passed,
  1 skipped.

## 2026-11-23: Content studio (R8)

- **What:** a versioned content studio for staff, at `/staff` → "Content studio".
  - **Backend:** `app/studio/` holds the models, checks, repository (in-memory and
    PostgreSQL) and service. Routes are in `app/api/routes_studio.py`.
  - **Frontend:** `web/src/staff/studio/` holds the editor, check results, diff,
    preview, review panel, version history with rollback, and the audit trail.
- **Workflow:**
  - Any staff member can draft and preview.
  - A draft with blocking findings cannot be sent for approval.
  - Only an approver can publish, send back or roll back, and never their own revision.
  - Publishing re-checks the revision, makes it live in one transaction and rebuilds the
    search index atomically. The agent graph, staff tools and (later) MCP share the one
    catalogue object, so they all see the new version at once.
- **Approval adds no rates:** a published new tour without a costing row is searchable,
  but a quote request for it returns `TOUR_NOT_RATED` and goes to a specialist. The
  test proves this with the pricing engine.
- **Refactors:**
  - `parse_document` now delegates to `parse_text`, so studio Markdown is parsed by the
    same curation rules as the shipped files.
  - `Catalogue` holds one immutable snapshot with a `replace()` swap.
- **Bug fixed:** `MIRA_DATABASE_URL=` (blank) was read as a database URL, so the API hung
  for 30 s trying to connect, then exited. Blank now means "no database"; a test covers it.
- **Tests:**
  - `tests/unit/test_studio.py`: 23 tests, covering all seven STUDIO-* cases.
  - `tests/integration/test_studio_api.py`: sessions, CSRF, roles, the review pause,
    reindexing and HTTP rollback.
  - `tests/integration/test_pg_studio.py`: the PostgreSQL repository. It needs
    `MIRA_TEST_DATABASE_URL`; Docker was not running here, so it was skipped.
  - `web/e2e/content-studio.spec.ts`: in Chrome, the agent drafts, an embedded price is
    blocked, the agent fixes it and submits, the approver publishes, and the page is live.
- **Results:**
  - Eval R8: 7/7 cases pass (they were "planned" before).
  - Backend: 293 passed, 1 skipped. Playwright studio: 3/3 passed.
  - Lint and types are clean on both sides.

## 2026-11-23: Mira MCP server (bonus)

- **What:** `app/mira_mcp/`, built on the MCP Python SDK 2.3. The SDK's v2 API differs
  from v1 (`MCPServer`, not `FastMCP`), so I read the installed source instead of
  relying on memory.
  - **Tools:** `search_tours`, `get_quote` and `create_enquiry`, each with tool
    annotations (read-only, idempotent) that describe its real behaviour.
  - **Logic:** `MiraTools` holds it as plain async services. `server.py` is the protocol
    adapter. `__main__.py` runs it over stdio and logs to stderr.
- **Run it:** `uv run python -m app.mira_mcp`. Inspect it with
  `npx @modelcontextprotocol/inspector uv --directory backend run python -m app.mira_mcp`.
- **Shared code:**
  - `load_pricing`, `build_pool`, `build_tracing` and `studio_repo` in `app/api/main.py`
    are now public, so the API and the MCP process build their dependencies the same way.
  - `Tracing.turn` takes a trace name, so MCP calls get their own root trace.
- **New table:** `mcp_requests` (caller, key, request hash, result) stores idempotency
  keys.
- **Tests:** `tests/integration/test_mira_mcp.py` has 9 tests over the real MCP protocol.
  - Eight use the in-process client. They cover the tool listing, search (no drafts,
    expired offers or prices), S02 parity with the website's streamed card, the no-price
    hand-off flag, tool errors, enquiry confirmation and idempotency, cross-caller
    refusal, and enquiries about a tour and dates.
  - One launches the real `python -m app.mira_mcp` subprocess over stdio and gets $315
    for S02.
- **Results:**
  - Eval MCP-QUOTE-PARITY and MCP-ENQUIRY pass (they were "planned" before).
  - Backend: 302 passed, 2 skipped (both need a database).

## 2026-11-23: Consent-aware personalization (bonus)

- **Ranking:** `app/agent/recommend.py` is a deterministic, explainable ranker. The
  pricing node shows up to two related tours after a quote, with one sentence saying
  why.
- **Consent:**
  - Browsing history is read only with consent.
  - The existing visitor store already recorded views only with consent and deleted
    them on withdrawal.
  - Added `GET /visitor/consent` and a "Personalise suggestions" switch in the chat
    header (off by default).
- **Example (real data):** after a Sigiriya day tour quote (T01), a visitor without
  consent sees T08 and T09 (most shared places). A consenting visitor who looked at
  Mirissa whale watching (T05) sees T08 and T10, which also visits Mirissa, and the
  reply says it used their browsing.
- **Tests:**
  - `tests/integration/test_personalization.py`: 5 tests covering CONSENT-OFF, ON and
    WITHDRAW through the real `/agent` stream.
  - `web/e2e/consent.spec.ts`: opt in, remembered after reload, opt out (desktop and
    mobile).
- **Fixes:**
  - The switch now updates optimistically; it had looked unresponsive until the server
    replied.
  - The brand dot was squashed into an oval at phone width.
- **Results:** backend 307 passed, 2 skipped.
- **Still planned (6 cases):** UI-MOBILE-KEYBOARD, RETURN-STALE-QUOTE,
  UI-DROPPED-STREAM, ROUTE-SIMPLE, ROUTE-COMPLEX, JEV-AMBIGUOUS-MATCH.

## 2026-11-24: Stale quotes for returning visitors (RETURN-STALE-QUOTE)

- **Test setup:** two app instances share one quote store and one visitor store, the way
  two deployments share PostgreSQL. The second instance runs on a later booking date.
- **Bugs found and fixed:**
  1. **No record behind the promise.** When a saved quote could not be repriced, Mira
     said "a specialist will check it" but saved no enquiry, so no one was told. It now
     saves a flagged `no_price` enquiry linked to the old quote and shows a hand-off
     notice with the reference.
  2. **Passed dates were sent to a specialist.** A trip date that had passed got the same
     hand-off message. Mira now says the date has passed, clears it (keeping the tour and
     party) and asks when to travel instead.
  3. **A stale quote was never forgotten.** `VisitorStore.save` treated
     `last_quote_id=None` as "keep the old one", so the dead quote was re-checked on
     every visit. With bug 1 fixed, that would also have opened a duplicate staff
     enquiry each time. The store (in-memory and PostgreSQL) now saves the
     conversation's value exactly. This is safe because intake copies the profile into
     each new conversation first.
- **Tests:** `tests/integration/test_returning_stale.py` has 5 tests covering:
  - an unchanged quote still standing a month later,
  - changed rates giving a new, labelled quote ($295 under the 25% override),
  - a passed date asking for a new date,
  - an unconfirmable quote handed to staff with a record,
  - the stale quote being forgotten afterwards.
- **Results:**
  - RETURN-STALE-QUOTE passes. 5 eval cases remain planned.
  - Backend: 312 passed, 2 skipped.

## 2026-11-24: Resilience, accessibility and privacy (UI-DROPPED-STREAM, UI-MOBILE-KEYBOARD)

- **Dropped stream:**
  - The chat had no handling for a failed or cut-off agent stream, and there was no
    render error boundary.
  - Added `onError` on `CopilotChat`. It shows a plain notice ("Nothing has been booked
    or charged … send your message again") that can be dismissed. The raw error never
    reaches the page.
  - Added `app/error.tsx`, using the stable `retry` prop documented for this Next.js
    version in `node_modules/next/dist/docs`.
  - `web/e2e/resilience.spec.ts` intercepts the run request in the browser, so no model
    is needed. It covers a connection reset and a stream that starts and then errors.
- **Accessibility:**
  - `web/e2e/accessibility.spec.ts` runs an axe WCAG 2.2 AA scan of the traveller and
    staff pages, checks keyboard-only use (Tab order, visible focus, Space toggles
    consent, typing in the message box), and checks for sideways scrolling at phone width.
  - `@axe-core/playwright` is pinned to 4.14.0. The newest release was a day old, so I
    took one published five weeks ago.
  - **Real finding:** the primary button was white on brand orange #F26B1D, a contrast of
    3.05:1 (AA needs 4.5:1). It is now the brand orange mixed 74% with the brand black,
    #B8541A, at 4.86:1 (hover 5.7:1). This affects the booking form, staff sign-in and
    the studio.
  - The CopilotKit dev inspector and the Next.js dev overlay fail axe themselves. Both
    are development-only, so the scan excludes them. An axe gotcha: `exclude([...])`
    with an array means a shadow-DOM path, so each selector needs its own `exclude()`.
- **Privacy:**
  - The CopilotKit runtime sends usage telemetry unless `COPILOTKIT_TELEMETRY_DISABLED`
    is set. It is now set in the dev launcher, Compose and `.env.example`.
  - The cdn.copilotkit.ai requests seen in development come from the dev-only
    inspector, which is off in production and on remote hosts.
- **Eval harness:**
  - New `playwright` case mode (`app/evals/browser.py`). A case passes when every listed
    test passed in some project and failed in none.
  - If the web app isn't running, the case counts as an infrastructure error, not a
    Mira failure.
- **Results:**
  - UI-DROPPED-STREAM and UI-MOBILE-KEYBOARD pass through the harness.
  - Planned cases left: ROUTE-SIMPLE, ROUTE-COMPLEX and JEV-AMBIGUOUS-MATCH. All three
    need model credit.

## 2026-11-24: Security review of the new code, and fixes

- **Scope:** a security-reviewer agent read everything since `074e0bf` (studio, MCP,
  consent, stale quotes, staff proxy). It found no critical issues and no cross-visitor
  leak, but 1 high, 5 medium and 5 low issues. I checked each finding against the code
  before fixing it, with a test first where possible.
- **Fixes:**

  | Finding | Fix | Test |
  |---|---|---|
  | **H1** A small YAML "alias bomb" in a draft hung the whole API (I reproduced the hang). | The front-matter loader refuses anchors and aliases. Fields must be short text, or lists of short text. | `test_studio_hardening.py` |
  | **(found while fixing H1)** Two content regexes were quadratic. A 50,000-character draft took **10.8 s** on the money pattern and about **13 s** on the shared "kids stay free" rule, blocking every route. | Bounded repetition. A line-anchored lookahead form of the rule. Linear `strip_hidden_comments()` replaces `<!--.*?-->`. Worst case is now under 0.1 s. | speed tests at the size limit |
  | **M1** Checks were easy to dodge (zero-width characters, fullwidth ＄, ₹, AUD, amounts in words, unclosed `<!--`, other phrasings aimed at the assistant). | NFKC normalisation and removal of format characters. Wider currency and number-word patterns. A stricter studio-only set of "addresses the assistant" patterns. | 9 cases |
  | **M2** Front-matter text (title, category and others) was never checked. | Every text field gets the same scan as the body. | 4 cases |
  | **M3** A studio-created page could not be taken down. | "Withdraw this page" (approver only). Shipped pages still "Restore the original file". | `test_a_studio_page_can_be_withdrawn` |
  | **M4** A page's type could change, and an exclusion such as the expired T14 offer was only a warning. | A type change is blocked. A page that would stay hidden is blocked. Publishing a page that isn't live now (T15) is flagged clearly. | 3 tests |
  | **M5** The MCP process, and any second API worker, never saw later publishes. | `StudioService.watch()` polls the live-revision set every 30 s and rebuilds when it changes. Rebuild skips an unreadable stored revision instead of failing startup. | 2 tests |
  | **L1** Idempotency: a cancelled call could release its key after saving (risk of a duplicate), and a crashed call blocked its key forever. | Only real errors release the key. A reservation stuck for 10 minutes can be reclaimed by the same request. | 2 tests |
  | **L2** An MCP client could flood the staff queue. | A per-caller limit of 30 saved quotes or enquiries per 10 minutes. Replays don't count. | 1 test |
  | **L3** Reading the consent setting issued a 180-day visitor cookie on page load. | GET never creates a cookie, and it is `no-store`. | Playwright |
  | **L4** PostgreSQL browsing history had no cap and no order. | `WITH ORDINALITY`, newest 20. | (needs a database) |
  | **L5** A submit could overwrite a newer edit of the same draft. | Compare-and-set on status **and** content (both stores). | 1 test |

- **Left as is, with reasons:**
  - **MCP confirmation:** `confirm` is chosen by the client model. It is documented as
    a confirmation hint, not consent. The write limit and the lack of contact fields
    contain the risk.
  - **MCP caller identity:** the stdio principal is the local OS user.
- **Results:**
  - Backend: 348 passed, 2 skipped. ruff and mypy are clean.
  - Playwright: studio, consent, resilience and accessibility suites pass. One
    resilience run failed right after a dev-server restart and then passed 12 out of 12
    on repeat. I'm recording it as a cold-start flake.

## 2026-12-18: Documentation pass

- **Goal:** make every README and document complete and accurate against the current
  code, so a new reader can run, operate, extend and troubleshoot Mira from the docs alone.
- **Added:**
  - `docs/api.md`: every HTTP route with its authentication, limits and errors, the AG-UI
    event stream, the web server routes and the three MCP tools.
  - `docs/user-guide.md`: the traveller chat and the staff console, including every
    content studio check and what it means.
  - `docs/troubleshooting.md`: symptoms, causes and fixes taken from the real error
    messages, log lines and exit codes.
  - `docs/operations.md`: health checks, logs worth alerting on, backups, secret
    rotation, schema upgrades and running more than one API process.
  - `CONTRIBUTING.md`, `backend/README.md` and `web/README.md`.
- **Corrected:**
  - `make check` was described as everything CI runs. It skips the web unit tests and
    the Docker builds, so the README and testing guide now say so.
  - The testing guide still said 92 evaluation cases; the suite has 96.
  - The PostgreSQL test command pointed at the app database. It now uses a separate
    `mira_test` database, because the tests write rows.
  - The README CI table now lists the web unit tests and brand tokens, and its
    Documentation table links every document.
- **Verified:** each command, setting, default, route and count was checked against the
  code. `ruff check` and the unit tests pass, and a link check over every Markdown file
  outside the dataset found no broken relative links or anchors.
