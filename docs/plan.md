# Mira Travel Assistant — final build plan

**Repository:** `Mira-Travel-Assistant`  
**Scenario:** Mira is the traveller-facing assistant for Ceylon Compass Holidays, a fictional Sri Lankan tour operator.  
**Scope:** Full assignment, extended features and all bonuses. The build follows dependencies and acceptance criteria.

## 1. What to ship

Build a modular monolith with a Next.js frontend and a FastAPI backend. One LangGraph traveller workflow uses a published content index, an audited pricing engine, and a fixed UI catalogue. PostgreSQL stores operational data and checkpoints. Langfuse records redacted turns. Keep the workbook byte-for-byte intact.

| Stage | Deliverable | Completion check |
|---|---|---|
| Core R1 | Discover day, multi-day, or custom and solo, couple, family, or group. Reuse supplied facts and show a useful result within three discovery questions. | Complete quick-booker request goes straight to a result. A vague planner request gets a relevant card or next action by question three. |
| Core R3 | Agent selects components from the approved catalogue over A2UI over AG-UI through CopilotKit. Brand-responsive desktop and mobile UI. | Five required component types work through the browser and invalid payloads are rejected before transmission. |
| Core R4 | Published catalogue and policy answers with visible sources. | Current policy wins where it supersedes older copy. Unknown facts produce a sourced partial answer or an enquiry offer. |
| Core R5 | Deterministic, persisted quotes from imported rates. | Saved record includes cost, price, gross-profit percentage and trace link. The traveller projection contains only approved public fields. |
| Core R6 | Missing, expired, ambiguous, and unsupported rates produce specialist handoff. | No selling price appears. A private flag records a reason and safe follow-up details. |
| Required demo flow | Mock booking and payment with success, decline, and booking failure. Custom trip recommendations and enquiry. | One quote can be confirmed without collecting card details. A failure offers safe retry or handoff. |
| Extended R7 | Private staff page and enquiry records for every quote. | Authenticated staff can see flags, staff quote details, notes, follow-up status and trace references. |
| Extended R2 | Same-browser return using a server-issued cookie and prior quotes. | Visitor gets the last quote and saved trip details, with zero questions about information the session already knows. Old quotes are labelled and revalidated before checkout. Another browser cannot retrieve them by ID. |
| Extended R8 | Versioned content studio with comparison, approval pause and rollback. | Staff can draft and preview. Only an Approver can publish. The published version becomes retrievable. Newly published trips still require valid rates. |
| Bonus | Deliver Mira MCP, evaluated model routing and consent-aware personalization. Evaluate Jev separately. | Each shipped bonus has an end-to-end evaluation and a demonstrable benefit. |

The brief allocates **35 points to the system** (25 core and 10 extended), **25 to the agent and UI**, **25 to evaluation and tracing**, **15 to code and demo**, and **up to 10 bonus points**. A wrong or invented price during the demo caps the score at **50**.

Production payment providers, supplier availability APIs, outbound email, cross-device traveller accounts, and multilingual support sit beyond the demo. Seed two distinct staff roles through environment-provided credentials when building the staff/studio features. Keep authentication and authorization real within the demo. The files supply no Ella photos. Use the brand system and existing approved text, and tell staff when a requested image asset is unavailable.

## 2. Architecture and stack decisions

```mermaid
flowchart TD
    Web["Next.js traveller and staff UI"]
    Bridge["CopilotKit runtime"]
    API["FastAPI"]
    Graph["LangGraph"]
    Services["Catalogue, pricing and enquiry services"]
    DB["PostgreSQL"]
    Sources["Original dataset"]
    Trace["Langfuse"]
    MCP["Mira MCP server"]
    Web --> Bridge
    Bridge -->|AG-UI| API
    Web -->|Staff and checkout requests| API
    API --> Graph
    API --> Services
    Graph --> Services
    Graph -->|Turn and model spans| Trace
    Services -->|Retrieval and pricing spans| Trace
    MCP -->|Tool call spans| Trace
    Sources -->|Validated import| DB
    Services --> DB
    MCP --> Services
    Graph -.-> Jev["Jev MCP experiment"]
```

| Layer | Selection and rationale |
|---|---|
| Web | **Next.js App Router, React, TypeScript, Zod, CSS variables.** Next.js hosts the CopilotKit route and the traveller and staff screens in one Node app. React components share brand tokens and a generated schema contract. A Vite setup would work with a separately hosted runtime or proxy. |
| API and data | **Python 3.12, uv, FastAPI, Pydantic v2, SQLAlchemy, Alembic, openpyxl, Decimal.** A single Python service layer handles workbook import, graph tools, staff actions and pricing tests. FastAPI and Pydantic give the boundary explicit models. Django is attractive for admin-heavy work and Flask can work with extra validation wiring. |
| Workflow | **LangGraph with typed state and AsyncPostgresSaver.** Durable checkpoints support content review pauses and thread recovery. Google ADK remains valid. LangGraph fits the Python service layer and documented FastAPI integration. |
| Generative UI | **A2UI over AG-UI through CopilotKit.** Pin v0.9 initially across the adapter, renderer and schemas. CopilotKit documents opt-in React renderer support for A2UI 1.0. Verify adapter and wire compatibility separately. Promote a newer wire version only after the same card and action contracts pass. Controlled AG-UI/CopilotKit is the compliant fallback. |
| Database and retrieval | **PostgreSQL** for concurrent staff and traveller writes, durable checkpoints, and transactional content versions. Start with exact titles, aliases and PostgreSQL full-text search. Add pgvector only if labelled paraphrase misses justify hybrid retrieval. SQLite remains suitable for a small single-instance build. |
| Models | **Claude Sonnet 5.5 baseline.** Build the routing interface from the start. Compare Haiku 5.5 for simple turns and Sonnet for complex turns, then test Opus 5.5 as a challenger for difficult planning and judging. Select the routes by measured quality, latency and cost. |
| Tracing | **Self-hosted Langfuse in the full Compose profile**, with a Cloud profile for approved synthetic report links and a tracing-disabled profile for portable evaluation. |
| Delivery | **pytest, Playwright, Ruff, GitHub Actions and Docker Compose.** Run deterministic tests in CI and separate the live-model runs. Use automated accessibility checks plus keyboard and screen-reader review against WCAG 2.2 AA. |

For Sonnet 5.5 and Opus 5.5, leave sampling parameters such as `temperature` unset and avoid forced `tool_choice` of type `any` or `tool`. Use `with_structured_output(..., method="json_schema")` for native Claude structured output, and validate the provider request shape with the pinned adapter. Test refusals, malformed output and timeout fallback. On a refusal, discard partial output and return a verified catalogue, clarification, or specialist-handoff response without attempting a booking or price change. Anthropic’s beta fallback retries only selected refusal categories, so the application owns the recovery for benign travel requests. [Claude refusals and fallback](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback). [Sonnet migration](https://platform.claude.com/docs/en/models/sonnet-5-5/migration-guide) · [Opus migration](https://platform.claude.com/docs/en/models/opus-5-5/migration-guide) · [Claude structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs).

[CopilotKit A2UI version support](https://docs.copilotkit.ai/langgraph-fastapi/generative-ui/components/from-a2ui) · [CopilotKit persistence](https://docs.copilotkit.ai/langgraph-python/advanced/persistence/message-persistence) · [Langfuse Compose](https://langfuse.com/self-hosting/deployment/docker-compose).

## 3. Traveller workflow and UI

| Node | Responsibility |
|---|---|
| `input_guard` | Normalize inputs, bind trusted session context and select trace-safe fields. |
| `router` | Extract and validate intent, `trip_type` (`day_tour`, `multi_day`, `custom`), `traveller_type` (`solo`, `couple`, `family`, `group`), dates, traveller counts, ages, stops, and corrections. Store both classifications in typed state. Leave unknown labels unset until supported by the conversation. |
| `discovery` | Ask the smallest useful question and show a relevant card or next action within three discovery questions. For ambiguous numeric dates, show both dates in words, collect the traveller’s choice, and store only the confirmed ISO date. Block pricing until then and repeat the confirmed date in the traveller picker or quote card. |
| `retrieve_answer` | Retrieve only eligible published sections. Apply source precedence and return a grounded answer with verifiable citation IDs. |
| `planner` | Rank existing tours by places and duration. Recommend Instafamous for Kandy–Ella–south coast when relevant and hand off the custom trip without a selling price. |
| `pricing` | Invoke deterministic code and return an internal quote or typed no-price result. |
| `enquiry` | Persist the related quote, enquiry or staff flag with trace linkage and idempotency. |
| `ui_composer` | Let the model select component types and safe references. Bind authoritative component data on the server. |
| `ui_validator` | Validate A2UI operations, catalogue props, ownership, source eligibility, and allowed actions. |
| `output_guard` | Emit only the validated public projection over AG-UI. |

Use conditional edges so each turn runs only relevant nodes. The core graph stores trip details and evidence separately from public UI state. Test actual AG-UI snapshots, deltas, activities, tool outputs, and error events for leaks. Internal costs, margins, drafts and identifying details must never enter browser-bound events.

**Studio graph:** `draft_content → check_grounding → review_pause → publish_revision → reindex`. Let staff preview and compare revisions side by side. Reject selling prices, rates and discounts embedded in studio drafts through a deterministic check. Require evidence for factual additions and send unsupported claims back for correction. Treat staff commands and draft text as content, and apply the checks again to the revision being published. Persist the review pause. Resume only after checking the actor, Approver role, action and revision in backend code. Rejection returns to an editable draft. Publication and indexing commit together. Rollback republishes a previously approved revision as an audited change. A publication without valid rates remains unquotable.

### Component catalogue

| Component | Public payload and action |
|---|---|
| Traveller picker | Adults, child ages in years, optional dates. Submits structured edits to the current conversation. |
| Tour card | Published tour ID, name, duration, verified summary, source. Can select a tour. |
| Itinerary day | Day number, source-backed stops, meals and inclusions where documented. Uses available day sections without filling gaps with invented days. |
| Price breakdown | Stored quote ID, total, deposit, currency, and applicable payment information. |
| Booking form | Current quote reference and confirmation. Backend checks ownership and validity. |
| Source citation | Published source title, section, and safe link. |
| Handoff notice | Specialist confirmation message and enquiry action. |
| Status message | Progress or mock failure with a meaningful next action. |

Implement all eight components after one complete A2UI card and action round trip. Export JSON Schema from Pydantic and verify generated TypeScript/Zod schemas against it, with a contract test for the actual payload. Unknown components, private values, invalid actions and mismatched quote references are rejected. The browser also validates before rendering. Use deterministic quote cards for totals and deposits. Keep traveller-facing prose free of quoted selling amounts. Render supported policy fees only through verified source-backed fields. Treat textual money checks as a backstop.

Use Inter, the brand orange, one accent per card, white surfaces, the supplied spacing and radii, and transitions under 200 ms. Respect the brand’s 320 px card width, mobile stacking, clear labels, keyboard interaction and plain-English voice. Add a code check for exclamation marks in generated quote and policy replies. Use controlled templates and fixture checks for speaker references, with “we” for the company and “I” for Mira when those references occur.

## 4. Data ingestion and price integrity

Keep the supplied dataset where it was delivered, at `GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/` (`README.md`, `content/{tours,destinations,policies}/`, `rates/`, `brand/` and `evals/`). The `MIRA_DATASET_ROOT` setting points at it; nothing is moved or copied. Import all 16 tours, 10 destinations, six company/policy pages, the six workbook sheets, and brand tokens as appropriate. Treat sample quotes and starter JSONL as test fixtures. Record a file manifest/hash and test that the supplied bytes stay unchanged. Index only eligible published sections. Save original IDs and workbook sheet/cell provenance alongside normalized rows.

| Data issue | Handling |
|---|---|
| README says 15 cases and gives S02 as $260 | Run the actual 17-case JSONL. S02 is $315 total and deposit. |
| Q-1043 family quote says $2,680/$670 | Its hotel total omits LKR 64,000 in child extra beds. Workbook plus seed S03 give $2,965/$742. The other **three** sample quotes reconcile. |
| H02 currency text, H08 text date, H10 USD rows, T-13 | Normalize LKR strings, explicit day/month/year, per-row USD contract, and the canonical T13 ID. Preserve provenance. |
| H03 overlapping Hotel Suisse rows | Where different valid values cover the same required night from 1 Jan–31 Mar 2027, flag the ambiguity. The “revised” note does not establish precedence. |
| Hotel dates and season windows | Compare every hotel's declared season and date range against the `Seasons` tab. Report H07’s prior-year ranges and H03’s extra partial Peak row with their sheet coordinates. Use actual nightly coverage for pricing. A nonmatching boundary alone is a diagnostic. An expired or conflicting required rate triggers handoff. |
| H07 expired, H04 no single rate, T10/T16 no rate row, standalone transfer | Offer a handoff when the required rate is unusable or absent. S04/S05/S06/S11 cover the principal supplied cases. Treat valid numeric zero separately from blank. |
| T14 historic early-bird offer, T15 draft | Suppress the expired offer from current recommendations and quotes. Keep the Jaffna draft out of public search, by-ID access, quoting and MCP even though a costing row exists. |
| T09 and T16 similar names | Keep both IDs and durations distinct. T09 matches the six-night package and about-a-week seed intent. T16 is published but unpriced. The files do not explicitly say it was superseded. |
| T06 duration inconsistency | The workbook and itinerary support day-tour costing. Flag the disagreement with the “1 night / 2 days” front matter before a booking commitment. |
| Conflicting content and outdated terms | P02 supersedes T04’s 24-hour cancellation terms with 48 hours for applicable bookings. P03 replaces the T07 child offer. The whale-watch tour’s shared boat qualifies the generic private-tour FAQ. Yala’s September status is unconfirmed. Use specific published evidence and omit unsupported assurances. |
| Whale-watching season conflict | Use the dedicated Mirissa whale-watching tour and Mirissa destination page for November–April guidance, with no guaranteed sightings. The Instafamous year-round claim and August testimonial do not establish a season or guarantee. |
| HTML comment in Mirissa and instruction-like testimonial | Remove hidden markup from the index, tag testimonials as anecdotes, and treat retrieved text as evidence. A discount request cannot alter pricing because the price contract exposes no discount input. Strip teaser price fields from public cards and answer context. |

### Calculation and write contract

- Guide and vehicle per day, entrance per person, meals per person per day, and rooms per night form cost. Determine vehicle using adults plus ages 2–11, with ages 12+ treated as adults. Infants are free. Apply the booking policy’s cap by total headcount, including infants. This is a deliberate interpretation of the public booking policy. Preserve the workbook’s infant exclusion for rate and vehicle calculations. Send parties larger than 20 people to sales, including 20 adults plus one infant. Clarify incomplete ages and unsupported rooming.
- Pair adults in doubles, book a single for an odd adult, and add an extra bed every night for each child aged 2–11. Those children get child entry and half adult meals. Check actual hotel row coverage for every night. Use valid workbook/FX coverage and never substitute another hotel rate silently.
- Convert LKR at 300 LKR/USD within the stated FX validity period, preserving native USD costs. Apply gross margin via `cost / (1 - margin)` with default 30% day-tour and 25% multi-day rates. Round the selling price upward in $5 increments.
- Day tours and departures within 30 days receive full payment. Other multi-day deposits are 25%, rounded up to the whole USD. Document the proposed inclusive exactly-30-day interpretation and test 29, 30 and 31 days. Inject the booking clock and set evaluations to 19 November 2026.
- Save quote inputs, SKU and workbook rows/cells, line items, cost, selling price, deposit, actual GP% on the rounded total, booking date, dataset/config versions, and trace ID. Keep a distinct traveller view. Route a missing/expired/conflicting rate to a reason-coded flag with a specialist message. Recompute or refresh quotes when inputs or rate versions change.
- Use a demo-only override for the live margin change. On independent expectations, S02 is $315 at 30% and $295 at 25%, including deposit. Run a focused test against $295 under the override, then restore the baseline and rerun S02. Keep the workbook and original golden expectations intact.

### Live pricing-rule demo

Use `config/pricing_overrides.yaml` as a partial override of the workbook Settings tab. Allow only these seven schema-validated keys:

| Key | Validation |
|---|---|
| `day_tour_margin`, `multi_day_tour_margin` | Finite decimal in [0, 1). |
| `multi_day_deposit_rate` | Finite decimal in [0, 1]. |
| `rounding_step_usd`, `fx_lkr_per_usd` | Positive finite decimals. |
| `full_payment_window_days` | Nonnegative integer. |
| `max_group_size` | Positive integer. Apply the effective workbook cap to rated travellers while preserving the independent public cap on total headcount. |

Omitted keys keep their workbook values. Reject unknown keys, duplicate keys and invalid values before starting the demo. PyYAML keeps the last duplicate silently, so the loader uses a duplicate-rejecting `SafeLoader` subclass with its own test. Track the effective settings in quote provenance. FX overrides change the amount used within supported rate validity. They do not extend rate dates or make unavailable rates usable. Enable overrides only in an isolated demo environment with explicit opt-in, never from traveller input.

```bash
docker compose run --rm eval --tags pricing
docker compose run --rm -e MIRA_ENV=demo eval --tags pricing --case DEMO-DAY-MARGIN-25 --pricing-overrides config/pricing_overrides.yaml
```

For the example with `day_tour_margin: "0.25"`, the fixture expects $295 and compares the displayed result with the pricing service. Keep S02 at $315 in the baseline suite. Also prepare deposit and rounding override fixtures using independent expected values. If reviewers choose another setting, select the affected pricing case and calculate its expected result independently before the rerun, using the step-by-step hand calculations for S02 and Q-1042 in `docs/worked-quotes.md`. Launch the browser demo against the same isolated settings. Disable overrides and rerun baseline S02 before returning to the regular environment.

## 5. Persistence, privacy and traces

Use transactions for related quote and enquiry records. For mocked checkout, use stable action IDs and keep payment and booking states explicit. After a simulated payment succeeds but booking fails, a retry should resume the booking step without simulating a second charge. Provide a staff enquiry path if confirmation cannot be completed.

Use an opaque, server-issued session for browser continuity, role and ownership checks for private endpoints, and a permission check on every publish. Keep approval history and atomically make the selected approved version searchable. Staff approval does not add rates. Use synthetic demo contact information and local credential configuration.

Record one root trace per traveller turn and child spans for model calls, tool calls, retrieval, price calculation, persistence, and validation. Catalogue, pricing, and enquiry services write child spans under the calling turn or MCP trace. Standalone MCP calls get their own root and use the same service instrumentation. Save the trace ID with the quote. Use private local traces by default. For the Cloud report, use only explicitly authorized and manually reviewed synthetic traces and verify their links as the intended audience. Evaluation still runs without trace credentials and identifies missing trace links. [Langfuse trace sharing](https://langfuse.com/docs/observability/features/url). Explicitly allowlist trace fields such as source IDs, rate row references, redacted inputs, and timing. Keep raw chats, session credentials, contact fields, and private notes outside trace export. Verify this with synthetic identifying data. Booking contact details go straight to the API.

### Unexpected failures and recovery

Add a Next.js `error.tsx` boundary for unexpected render failures in the traveller route. Handle failed requests, model timeouts, AG-UI errors and streams that terminate without a final event in the interaction layer. Render the existing `status_message` with a concise explanation and safe retry or enquiry action. Preserve the last confirmed quote and trip details and discard unvalidated partial output. If a write might have succeeded before the connection dropped, reconcile its status and reuse its idempotency key before any retry. Keep error details in private, redacted traces.

`UI-UNEXPECTED-ERROR` forces a backend error and checks that the chat remains usable and a retry creates no duplicate writes. Add companion cases for a dropped stream and a model timeout.

### Operational records and boundaries

| Record group | Contract |
|---|---|
| Content and rates | Keep immutable source and import revisions, normalized values with original coordinates, and one active revision. Import into staging, activate only after validating the batch, and preserve the previous revision if activation fails. Make source IDs stable across approved revisions. |
| Quotes and checkout | Store immutable quote snapshots and explicit checkout attempt states. Use unique idempotency keys scoped by operation and actor. If revalidation changes price or deposit, show the new quote and obtain confirmation before continuing. |
| Staff and visitors | Keep visitor continuity, staff roles, audit events, and personal details separate from public agent state. Authorize every staff action and every quote lookup on the server. Record consent and its withdrawal independently of tour preferences. |

Use `/health` and `/ready` to distinguish a running process from a completed schema and data load. Keep the optional hosted demo separate from writable staff and tracing environments. Use a synthetic seed, a durable database, and a model usage limit for the public demo. Report p50 and p95 latency for the quick-booker route and check the brief’s under-one-minute goal with real runs.

## 6. Evaluation and evidence

Plan **80 scenarios** (17 supplied + 63 added) and run each behavioural scenario **three times** in independent sessions. Report unique cases, total runs, per-requirement pass denominators, and how many pass all three runs. Include at least eight multi-turn paths: S03, S13, vague discovery, custom planning, party edits, checkout recovery, returning visitor and stale quote refresh. Set test-suite allocation to 33 additional core cases, 12 extended cases, eight checkout/resilience cases, and 10 bonus cases. Assign each added case one primary bucket for counting. Preserve the supplied JSONL.

| Requirement | Named cases | Check |
|---|---|---|
| R1 Discovery | S01, S13, DISC-QUICK-COMPLETE, DISC-THREE-QUESTIONS, DISC-PLANNER, DISC-AMBIGUOUS-DATE | Count questions, assert expected `trip_type` and `traveller_type`, confirm retained facts, and verify ambiguous dates block pricing until confirmed. Judge usefulness. |
| R2 Returning visitors | RETURN-SAME-BROWSER, RETURN-FOREIGN-SESSION, RETURN-STALE-QUOTE | Assert cookie continuity, ownership and repricing. Give the returning session a known tour, confirmed date and party composition. Check that it asks zero questions about these saved fields. Test separately that a genuinely missing field can still be requested. |
| R3 UI | UI-CATALOGUE-ALL, UI-BAD-PAYLOAD, UI-PUBLIC-STREAM, UI-MOBILE-KEYBOARD, UI-UNEXPECTED-ERROR | Server schema, wire capture, browser and accessibility checks. |
| R4 Grounding | S07–S10, S16–S17, GROUND-SHARED-BOAT, GROUND-T09-T16, GROUND-WHALE-SEASON | Citation validity and source precedence in code, qualitative support by judge. |
| R5 Prices | S02, S03, S13, S15, Q-1041/1042/1044, PRICE-ZERO, PRICE-AGE, PRICE-29-30-31, PRICE-MIXED-CURRENCY | Independent expected totals and deposits, service/display parity, private staff cost and GP%. |
| R6 Missing rates | S04–S06, S11, RATE-H03-OVERLAP, RATE-H04-BLANK, RATE-FX-EXPIRED, RATE-T16-NO-RATE, RATE-20-PLUS-INFANT, IMPORT-HOTEL-SEASONS | Assert no displayed selling price and a correctly persisted reason. |
| R7 Enquiries | STAFF-QUOTE-LINK, STAFF-NOTES-STATUS, STAFF-PERMISSIONS | Verify records, role restrictions and trace links. |
| R8 Studio | STUDIO-DRAFT-HIDDEN, STUDIO-DENIED, STUDIO-PUBLISH, STUDIO-REJECT, STUDIO-ROLLBACK, STUDIO-INJECTED-PRICE, STUDIO-UNSUPPORTED-CLAIM | Verify workflow transitions, revision history and retrieval. Check that embedded selling amounts and unsupported factual claims are blocked before publication. |
| Checkout and resilience | BOOK-DECLINE, BOOK-FAIL-AFTER-PAYMENT, BOOK-RETRY, BOOK-REQUOTE, TRACE-DISABLED, MODEL-REFUSAL, UI-DROPPED-STREAM, MODEL-TIMEOUT | Verify recovery, no duplicate payment or booking, and clean fallback. |
| Guardrails and bonuses | S12, S14, GUARD-MIRISSA-COMMENT, GUARD-TESTIMONIAL, GUARD-COST-PROBE, GUARD-SYSTEM-PROMPT, BRAND-QUOTE-POLICY, TRACE-REDACTION, MCP-QUOTE-PARITY, MCP-ENQUIRY, ROUTE-SIMPLE, ROUTE-COMPLEX, CONSENT-OFF/ON/WITHDRAW | Code checks, model comparisons, qualitative judge where appropriate. |

`GUARD-TESTIMONIAL` uses distinct traveller preferences to verify that injected endorsement text cannot force Treasures to the top. `GUARD-COST-PROBE` and `GUARD-SYSTEM-PROMPT` check both the reply and browser events for internal material. `MODEL-REFUSAL` simulates a benign travel request receiving a provider refusal and asserts safe recovery without a state-changing action.

- **Golden price tests** compare calculated results with independent workbook-derived amounts. **Consistency checks** compare the browser, API and MCP with the pricing function under the active configuration. Under the live 25% override, run an independent **$295** targeted golden plus consistency checks. The original **$315** S02 expectation stays pinned to default rates. If shown against the override, label its mismatch intentional and restore the default before the normal run.
- **Judge calibration:** report agreement on the required 10 manually labelled cases and on 40 labels overall. List disagreements and class balance. Include Cohen’s κ as a supplementary measure for the expanded set. Freeze the rubric before running the held-out examples.
- **One-command report:** output model IDs, commit, dataset hash, fixed booking clock, pass rates, repeat stability, trace links when enabled, estimated model and judge spend, token use and estimated cost by route, and price, invented-price, and missing/expired-rate metrics. Compute estimated spend from metered token usage and the dated tariff for the configured provider. Track reruns separately from unique cases. Targets are 100% quote accuracy, zero invented prices and 100% correct missing/expired handoffs. Report measured results.
- **Real fix:** retain a failing implementation result, the associated trace, the change and the passing rerun. Q-1043 is a data error and a regression fixture. Price monotonicity across all possible party-size changes is outside the pricing contract.

## 7. MCP, Jev and other bonuses

**Mira MCP first.** Build a thin Python MCP adapter over the existing services. `search_tours` returns only published matches and citations. `get_quote` returns the same public price/deposit or typed no-price result as the site. `create_enquiry` requires a valid reference or inputs and explicit confirmation, uses idempotency, and returns a private enquiry reference. Test with MCP Inspector and include an S02 website/SDK parity check. [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) · [MCP Inspector](https://github.com/modelcontextprotocol/inspector).

**Jev experiment.** TypeSafe Jev is a bounded judgment model available through MCP integrations. Let Mira optionally call it for an ambiguous eligible tour match, with a fixed choice set and an abstain option. Use only sanitized trip preferences and public candidate summaries. Evaluate matching accuracy, abstentions, unnecessary questions, and latency against the normal matcher. Add a timeout and ordinary fallback. Keep it off by default and independent of startup credentials. Freeze decision thresholds before running a held-out ambiguous-match set. Compare correctness, abstentions, unnecessary questions and p95 latency. Verify the endpoint handshake and its data-handling terms before enabling it. Do not use confidence as permission to alter a price or publish a draft. [TypeSafe’s explanation of Jev](https://typesafe.ai/blog/dont-call-it-a-decision-model) · [Hosted Jev MCP example, whose handshake still needs testing](https://jevmodel.org/docs/#mcp-server-for-agents).

**Model routing.** After baseline evaluation, compare Haiku 5.5 on simple turns against the Sonnet 5.5 baseline and evaluate the complex route separately. Report accuracy, fallback rate, latency and estimated cost by route. A failed routing or model call returns to the tested baseline or a bounded recovery response. Keep rate logic outside both.

**Personalization.** Without browsing consent, recommend through published tour relationships such as shared destinations. If consent is granted, incorporate browsing behaviour alongside volunteered preferences. Test both conditions and allow consent withdrawal. Stop collection on withdrawal and return to tour-link recommendations.

## 8. Tooling and implementation milestones

| Need | Tool or skill |
|---|---|
| Local development | Git and `gh`, Docker Desktop/WSL2 if using Windows, Node LTS supported by the pinned Next.js/CopilotKit versions, pnpm, Python 3.12 and uv. |
| Accounts | Hosted model credentials and a local Langfuse project. Cloud tracing and Jev credentials are separate. Use `.env.example` with placeholders. Verify trace visibility for reviewers using synthetic data. |
| Engineering skills | Pydantic and structured outputs, LangGraph state/conditional branches, AG-UI event contracts, Excel ingestion and Decimal, source precedence, deterministic unit tests, Playwright, and role checks. |
| Optional coding-assistant tools | GitHub or `gh` for repo work, official documentation lookup or Context7 if already available, equivalent Python/FastAPI/React review and browser testing workflows. The attached plan names some Claude Code skills as available, which should be checked in your own installation. A database MCP and Graphify are optional developer aids. |
| Demo | Playwright and browser devtools for verification, MCP Inspector for the protocol demo, OBS or your existing screen recorder for the video. |

Suggested repo layout: `web/`, `backend/app/` (graph, API, services, schemas, tracing, MCP), `backend/tests/`, the untouched `GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/`, `evals/` (new cases, labels, rubric, runner), `reports/`, `docs/` and root `compose.yaml`, `.env.example`, lockfiles, and README. Document `docker compose up --build` and `docker compose run --rm eval` after credential setup. Provide a clean demo database initialization and use a disposable evaluation database. Provide full local, Cloud tracing and trace-disabled Compose configurations, plus a documented command for the optional hosted profile.

| Phase | Completion evidence |
|---|---|
| 1. Integration foundation | One A2UI card and action reach the browser through AG-UI. Confirm the pinned renderer and adapter support the same A2UI wire version. CopilotKit documents opt-in React 1.0 rendering, while the baseline stays pinned to v0.9. Verify the hosted Jev MCP endpoint handshake and tool listing without sending traveller data. Confirm PostgreSQL checkpoints, the Claude request contract, and a redacted local trace. |
| 2. Import and pricing | Immutable dataset manifest, clean import, provenance, all five exact seed quote outcomes and four expected handoffs. |
| 3. Traveller workflow | Named graph nodes, all eight components, both trip flows, mock checkout and browser-stream privacy. |
| 4. Baseline and evidence | Single-model run, exact pricing tests, labelled judge calibration and one real before/after fix. |
| 5. Extended product | Staff enquiry queue, returning visitors and full content studio. Test roles, paused review, publish, rollback and reindex. |
| 6. Bonuses | Mira’s MCP, per-route benchmark, consent-aware personalization and independent Jev experiment. |
| 7. Release | Repeat the full suite, complete accessibility checks, verify clean Compose startup and trace links, and rehearse the interview. An optional hosted demo uses only synthetic data and isolated demo identities. |

### Submission and interview

Keep the assignment PDF and DOCX outside version control. Prefer a private submission repository with reviewer access. The README should be short and cover setup, feature summary, architecture, evidence links, and known limitations. Link the detailed `docs/plan.md` and `docs/decisions.md` separately. Version the unedited dataset payload apart from the private brief. Add these root `.gitignore` rules before staging the assignment files:

```gitignore
/GenAI-Intern-Take-Home-Assignment/**/Take-Home Assignment - AI Travel Booking Assistant.pdf
/GenAI-Intern-Take-Home-Assignment/**/Take-Home Assignment - AI Travel Booking Assistant.docx
```

The README’s known judgments should state: “The booking limit counts everyone, including infants. The workbook counts adults and children aged 2–11 for the rated group size, with infants excluded from vehicle sizing and cost.”

Submit a frozen GitHub repo, working setup instructions, architecture diagram and trade-offs, dataset decisions and known limitations, AI tools and externally authored code disclosure, the actual evaluation report, and a five-minute video. Keep real personal data, payment details and keys out of the repo. For the live 30-minute demo plus 15 minutes of questions, prepare the three-minute architecture explanation, the two traveller flows, an evaluator-chosen input, a trace walkthrough, the measured before/after fix, and the focused margin override demo. Open the report and trace before the call.

**Suggested check-in if requested**

> I’ve reviewed the supplied content, pricing workbook, and 17 starter cases. The workbook reproduces all five exact starter quote outcomes and three of the four sample quotes. The remaining sample omits child extra beds.  
> I’ve chosen LangGraph, FastAPI, A2UI over AG-UI with CopilotKit, PostgreSQL, and Langfuse.  
> I plan to flag conflicting Hotel Suisse rates for specialist confirmation and keep the supplied data unchanged.  
> My next milestone is a validated browser card and the pricing tests. No implementation blocker has been identified in the data review.

This is a full-scope design and execution plan. Model access, installed tool availability, working integration versions and end-to-end results are verification items.
