# Design decisions

Companion to `docs/plan.md`. These decisions document how to handle the supplied files and turn them into reproducible tests.

| Decision | Rationale and regression |
|---|---|
| Preserve dataset bytes and track provenance | Store the manifest and file hash, import revision, original IDs, and workbook cells. Keep the assignment PDF and DOCX outside version control. Compare fixture outputs to the real 17-case JSONL. S02 is $315 rather than the stale README example. |
| Use workbook-derived quotes | Q-1043 omits LKR 64,000 for child extra beds. S03’s $2,965 total and $742 deposit are supported by the room rules. Q-1043 records a source discrepancy. |
| Count infants for the booking cap | The published 20-person limit applies to total headcount. The workbook’s infant exemption still applies to cost and vehicle sizing. `RATE-20-PLUS-INFANT` asserts staff handoff for 20 adults plus one infant. |
| Require explicit dates | Ask which date the traveller intended when both interpretations are valid. Withhold pricing until clarification. Store ISO dates, display them in words, and test `DISC-AMBIGUOUS-DATE`. Compute the 30-day cutoff inclusively as an explicit interpretation and test 29, 30 and 31 days. |
| Compare hotel dates with season windows | Report H07’s expired 2025/26 rows (`Hotels!29:31`) and H03’s extra partial Peak row (`Hotels!56`). Rows 13 and 56 overlap from 1 January through 31 March 2027. Charge only from unambiguous nightly coverage, flag conflicts and preserve all original cells. Known anomalies can be imported and reported without making affected quotes available. |
| Normalize without inventing rates | Parse H02’s currency text and H08’s text dates. Honor H10’s per-row USD annotation. Normalize T-13 to T13, preserve numeric zero, and treat blank amounts such as H04’s single rates as unavailable. |
| Separate published content from rate eligibility | T16 remains published, separate from T09, and unpriced. T10 can be recommended and handed off. T14 is a historic deal. T15 remains a draft even though it appears in the workbook. T06’s duration mismatch needs staff confirmation. |
| Resolve facts by source authority and specificity | Use current P02/P03 for cancellation and children. Use the dedicated whale tour for its shared boat and the whale tour plus Mirissa page for November–April and no guaranteed sightings. The Instafamous year-round phrase and August testimonial do not establish general season guidance. See `GROUND-WHALE-SEASON` and `GROUND-SHARED-BOAT`. |
| Treat retrieved and studio text as data | Remove hidden comments, tag testimonials as anecdotes, and prevent embedded recommendations, draft prices, or unsupported claims from becoming public. Cover `GUARD-TESTIMONIAL`, `STUDIO-INJECTED-PRICE`, and public-output tests for costs, margins and system instructions. |
| Keep fallbacks bounded | A transport fallback must still meet the brief’s protocol requirement. A model refusal yields a source-backed reply, clarification or handoff through the normal public response path. Test `MODEL-REFUSAL`. Render unexpected transport and backend failures through the public status component and reconcile uncertain writes before retry. Cover `UI-UNEXPECTED-ERROR`. |
| Isolate the live override | Baseline S02 is $315. The 25% demo-only margin override gives $295. Use the demo-only, schema-validated Settings overlay for both margins, deposit rate, rounding step, FX rate, full-payment window and rated group cap. Run the baseline pricing slice and an independent fixture for the chosen override plus consistency checks. The workbook and original golden values stay intact. |

Record the infant-cap interpretation in the README’s known judgments. For the submission, keep the README concise and link these decisions, the full plan, and the evaluation report.

## Implementation decisions (pricing core, 22 Nov 2026)

| Decision | Rationale and regression |
|---|---|
| Global tables fail closed | Settings, Seasons and Transport are needed for every quote. A duplicate or unreadable setting, a vehicle band gap, overlap or zero rate stops the import instead of pricing on partial data. Covered by `test_bad_vehicle_bands_fail_closed` and `test_bad_settings_fail_closed`. |
| Untrusted hotel rows block the hotel | If any row for a hotel has unreadable or reversed dates, an unclear currency note or an implausible amount (LKR 1,000–1,000,000 or USD 10–5,000 per room night), every night at that hotel goes to a specialist. Dropping only that row could hide a conflicting rate. |
| USD only when the note starts with "USD" | H10's notes read `USD (Cinnamon contract)`. Any other mention of USD in a note is treated as unclear and blocks the hotel. A text cell whose currency prefix differs from the row currency (for example `USD 120` in an LKR row) is unreadable. |
| Zero room and vehicle rates mean unavailable | A blank or zero room rate is never "free". Zero is valid only for guide, entrance and meals (beach stays have no guide; Galle Fort has no entrance fee). |
| Any overlap is a conflict | Two rate rows covering the same night always hand off, even when today's room types happen to match. |
| Ambiguous text dates are refused | `15/12/2026` is read as 15 December. `03/04/2027` (both parts ≤ 12) is refused and blocks the hotel. |
| Tour shape is checked | Day tours must be 1 day and 0 nights; multi-day tours must have days = nights + 1 and one hotel per night. Otherwise the tour is not rated. |
| FX validity uses the quoting date | The workbook says the rate is "fixed for quoting until 31 Oct 2027", so quotes made after that date hand off. Trips must also fall inside the Seasons tab's rate year. |
| Rounding is a ceiling | "Round up to the next USD 5" leaves an exact multiple unchanged (2,000 stays 2,000). The deposit is also a ceiling to the whole dollar (500 stays 500). |
| Content curation is rule-based and reported | Drafts and the expired T14 offer are never public. Hidden HTML comments, lines that address the assistant, teaser prices, tour cancellation sections (superseded by P02), "kids stay free" offers (superseded by P03) and the Instafamous "all year round" whale claim are removed before indexing, and each removal is logged as a content issue for staff. |
| Policy questions route to the policy page | Questions about cancellation, payment, deposits, children or diets boost the authoritative policy page above older tour copy. |

## Implementation decisions (agent and tracing, 22 Nov 2026)

| Decision | Rationale and regression |
|---|---|
| Backend-built A2UI surfaces | CopilotKit's documented flow lets the model write UI operations, which could put prices on screen. Surfaces are built and validated by backend code and sent as `show_ui` tool results; the runtime's A2UI middleware paints them, and the model gets no render tool (`injectA2UITool: false`). `test_agui_stream.py` validates every payload on the wire. |
| Event allowlist | The LangGraph adapter emits RAW events carrying whole node state. `PublicMiraAgent` passes only allowlisted AG-UI event types, strips raw copies and masks errors. |
| Raw traveller text is never traced | Regexes catch emails, phones and cards but not names, so spans record a description of the message plus structured router fields. `test_tracing_privacy.py`. |
| Anthropic SDK spans are kept | They add model, token usage and stop reason with no content. Re-check this on SDK upgrades: the eval suite will assert no traveller text in exported spans. |
| Adults-only means no children | "For 2 adults" with no children mentioned is a complete party; children named later replace it (live S02 finding, `test_adults_only_means_no_children`). |
| Tests never call the model | `create_app` accepts an injected model client; graph tests use a scripted fake so they are deterministic and free. Real-model behaviour is measured by the eval suite. |

## Sri Lankan context (23 Nov 2026)

| Decision | Rationale |
|---|---|
| Traveller prices in USD, internal costs in LKR | Mira sells to international travellers, and the brief's expected quotes are in USD (S02 $315). Sri Lankan inbound operators commonly price packages for foreign guests in USD. Every supplier rate, cost line and the gross-profit basis stays in LKR, converted at the workbook's fixed quoting FX rate. |
| No LKR equivalent shown to travellers | The workbook rate is the company's costing rate, not a market rate. Showing "about LKR …" beside a USD price would look like a currency offer the company has not made. |
| Sri Lanka time and formats for staff | The booking clock runs in Asia/Colombo. The staff console shows times as SLT and costs as "LKR 9,000". The booking form suggests a +94 number but accepts international ones, since most travellers are abroad. Pages declare Sri Lankan English (`en-LK`). |

## Content studio (R8, 23 Nov 2026)

| Decision | Rationale |
|---|---|
| Workflow: draft → checks → in review → published, or rejected | "In review" is the approval pause the plan asks for. Drafts and revisions under review are never indexed, so Mira cannot cite them. |
| Separation of duties: an approver cannot publish their own revision | This is standard four-eyes control for customer-facing claims. The seeded agent drafts and the approver publishes. A second approver account is needed to publish an approver's own draft. |
| Checks are deterministic code and block before submission and again at publish | Embedded selling amounts, offers, absolute claims ("guaranteed", "all year round"), hidden comments, text addressed to the assistant, contradictions of published facts, and tour copy restating P02/P03 terms are blocked. Re-checking at publish catches changes to the live catalogue since submission. A model is never asked whether content is safe. |
| Missing rates are a warning, not a block | Staff may publish a page before its costing exists. Approval never adds rates: Mira still answers price requests for that tour with a specialist hand-off (`TOUR_NOT_RATED`). |
| Front matter `status` is ignored for studio revisions | The approval record, not the author's text, decides what is live. Curation rules still apply, so the expired T14 offer stays hidden even after approval (reported as a warning). |
| Publish swaps one immutable catalogue snapshot | The live revision changes in one transaction (with a partial unique index for "one live revision per page"). The search index is rebuilt completely, then swapped with a single assignment. Readers see the old or the new catalogue, never a mix. |
| Rollback publishes a copy; restoring removes the overlay | History is never rewritten. Rolling back to v1 creates v3 with `restored_from`, re-checked against today's rules. "Restore the original file" supersedes the studio version, and the shipped Markdown is served again. |
| Shipped dataset files are never written | Studio revisions live in `content_revisions` and overlay the files at startup. This keeps the supplied dataset byte-identical. |

## Mira MCP server (bonus, 23 Nov 2026)

| Decision | Rationale |
|---|---|
| A thin adapter over the website's own services | `get_quote` calls the same `price_tour`, saves through the same `QuoteStore` and builds its fields with the website's `price_card` projection. Parity holds by construction, and a test compares it with the streamed card for S02. |
| stdio transport, scoped to the local principal | The plan's test tool (MCP Inspector) and desktop clients launch servers over stdio, so the caller is the local OS user. A network transport would need real client authentication first; it is not exposed. |
| Published content only | Drafts (T15) and expired offers (T14) return the same "not a published tour" error as an unknown id, so a caller cannot probe for hidden pages. Studio approvals are served because the process rebuilds the same catalogue overlay at startup. |
| `create_enquiry` takes no contact details | The caller gets a private reference instead. This keeps personal data out of a channel with no consent or retention controls. |
| Confirmation and idempotency for the only write tool | `confirm=true` is required. The key is reserved before the work runs and scoped to the caller. A retry returns the same reference (`replayed: true`); the same key with different arguments is refused. |
| Ownership across callers | A quote can only be referenced by the caller that created it. Another caller gets the same answer as for an unknown id. |
| One root trace per tool call | Each call gets a root trace with child spans for retrieval, pricing and saving. The trace holds no free-text notes and no query text, only its length. |

## Consent-aware personalization (bonus, 23 Nov 2026)

| Decision | Rationale |
|---|---|
| Suggestions appear after a quote, at most two, with no prices | A quote is the natural moment for "you might also like". Prices come only from a quote the traveller asks for. |
| Without consent: shared destinations with the quoted tour, plus places the traveller named | Published tour relationships need no personal data. Volunteered preferences are what the traveller just said, not tracking. |
| With consent: tours this browser engaged with also count (shared places, same category) | Browsing is read only when `consent_browsing` is true; the code receives `None` otherwise. |
| The reply says which basis was used | Any suggestion that browsing contributed to is labelled "based on tours you've looked at", even when shared places also count. |
| Off by default; withdrawal deletes the history and stops collection | This matches the plan. The switch in the chat header updates instantly and reverts if the save fails. |

## Second hardening pass (16 Dec 2026)

| Decision | Rationale and regression |
|---|---|
| The browser cannot write agent state | The graph's input is the message list (plus CopilotKit's key) and its output is messages only. Trip, quote id and question count are internal. `test_browser_state_cannot_price_an_unpublished_draft`. |
| Quotes only for published tours | One helper gates the pricing node and the returning-visitor re-check on publication, and checkout refuses a tour withdrawn after it was quoted. `test_pricing_is_gated_on_publication`, `test_a_tour_withdrawn_after_quoting_is_not_charged`. |
| Price once per trip | A fingerprint of tour, party and dates decides when to re-price. "Thanks", an empty message or a failed router call no longer save another quote or flag another enquiry. A replayed run with no new message does nothing. |
| Deterministic input guardrails | Instruction-like requests about the assistant's own set-up get a fixed refusal with no model call; ordinary questions about rules or policies still reach the model. Card numbers, emails and phone numbers are masked before the model sees them. Card numbers, labelled security codes and labelled expiry dates are masked in the AG-UI input before the run starts, so the saved conversation never holds them. `test_guardrails.py`, `test_agui_input_masking.py`. |
| Currency-aware output guard | Replies are NFKC-normalised and every amount is read as (currency, value) in symbols, ISO codes and words. Amounts must match the quote or a cited page; discounts pass only when refused; internal terms and prompt echoes are blocked with a neutral reply. `test_output_guard.py`. |
| Party limits normalise, not crash | Ages 18 and over count as adults. More than 20 travellers goes straight to the group hand-off. A card that fails validation becomes a status message, never a broken stream. |
| At most two extra beds per room | READ ME rule 4 puts each child's extra bed in a parent's room. Two adults with two children in one double (S03) is the largest room the workbook and the golden quotes support, so a larger family is handed to Sales (`ROOMING_UNSUPPORTED`) instead of priced. Day tours are exempt. |
| Not-launched costing rows are not priced | T15's workbook row says it is not launched. `price_tour` refuses it (`TOUR_NOT_LAUNCHED`) and the studio warns before publishing. |
| T06 length conflict is flagged, not hidden | The page says 1 night / 2 days; the costing row is a day tour. The quote follows the workbook, a staff enquiry records the conflict, and the traveller is told a specialist will confirm the itinerary before booking. `test_a_tour_whose_length_conflicts_is_quoted_and_flagged_for_staff`. |
| Studio edits cannot overwrite each other | Each revision records the live revision it was drafted from; approval refuses if the page changed since or a new page's id was published meanwhile. |
| One shared content rule set | Curation of shipped pages and studio checks use the same rules for assistant-directed text, offers, stay-free claims and superseded cancellation headings, including front-matter fields. The shipped dataset parses to the same public sections. |
| One open payment per quote | A partial unique index and compare-and-set state changes mean a new idempotency key resumes the open attempt instead of charging again. The browser changes its key only after a decline. `test_pg_checkout_never_charges_a_quote_twice`. |
| Server-side staff sessions | Sign-out and password changes end sessions. Sign-in is limited per username and per client address; the address comes only from the web server, never from a browser header. |
| In-process limits | Rate limits and body caps protect model spend and the staff queue without a new dependency. They are per process, which is enough for one API instance; scaling out needs a shared store. |
| ItineraryDay card | Day plans are shown from the parsed day sections of the published page only, never padded or invented. |

## Completing the plan (18 Dec 2026)

| Decision | Rationale and evidence |
|---|---|
| Jev as an optional tie-breaker | Off by default and asked only when two or more eligible public tours tie. It receives known destination ids, trip length and type, party counts and public tour summaries, never names, contact details or free text. A fixed choice set plus abstain, a 3-second timeout and a fallback to the normal matcher on any other answer. Its choice only picks a tour; it never prices or publishes. The endpoint and its data-handling terms must be checked before it is enabled. `JEV-AMBIGUOUS-MATCH`. |
| Opt-in complex route | `MIRA_MODEL_COMPLEX_ROUTE=default` keeps the tested baseline. With `strong`, comparison and multi-part answers use the strong model and fall back to the default model on failure, recorded as `fallback_from`. The planner makes no model call. `MODEL-COMPLEX-ROUTE`; the measured comparison is `ROUTE-COMPLEX`. |
| Node errors become the public error card | A failing node shows a friendly `StatusMessage` with a Try again action instead of ending the stream. Saves are journaled, so a retry shows what was already saved rather than saving it again. A run-level error is left only for failures outside the nodes. `UI-UNEXPECTED-ERROR`. |
| `retry` wired, `request_quote` removed | Every action in the catalogue is now one the agent handles; a test checks this. |
| Studio warnings for images and new facts | A draft that names an image outside the approved brand assets, or adds measurable facts that are not on the live page, gets a warning. These are warnings, not blocks: the approver checks the facts. |
| One catalogue contract for both sides | A committed JSON summary of every card's fields is compared with the Pydantic models in a backend test and with the Zod definitions in a web test, so the two cannot drift silently. |
| Eval runs that match the plan | Case and tag filters, model overrides for routing comparisons, a demo pricing-override run (`DEMO-DAY-MARGIN-25`, $295 instead of $315), end-to-end turn latency with an under-one-minute check, and the host's commit recorded in reports built in Docker. |

### Where the build differs from the plan

| Plan | Built | Why |
|---|---|---|
| SQLAlchemy and Alembic | psycopg with `schema.sql` and a `schema_migrations` version guard under an advisory lock | A small schema with hand-written SQL is easier to review; startup migrations are idempotent. |
| PostgreSQL full-text search | In-process search over published sections | The content set is small, and search must match exactly what the curation step publishes. |
| Staged rate-import revisions | The workbook is imported into memory at startup with a manifest check | Rates change only with the supplied workbook; the import report lists every anomaly. |
| Separate enquiry, UI composer, validator and output-guard nodes | The same steps run inside the action nodes and a shared output guard | Fewer hops per turn with the same checks, each covered by tests. |
| A LangGraph pause for studio review | A revision status machine with approval by a second person | Reviews can take days; the status lives in the database rather than a held graph thread. |
