# Security

## Reporting a problem

Please report security issues privately through the repository's **Security** tab
(Report a vulnerability) rather than in a public issue. Include steps to reproduce and the
affected commit.

## Security model

- **No direct API access from the browser.** The Next.js server forwards every call with an
  internal token and a visitor id from a signed HttpOnly cookie.
- **Staff routes** need a signed HttpOnly session, a role, and an `X-Mira-CSRF` header on
  every write. Approvers cannot publish their own content changes.
- **The model cannot price or render.** Prices come from deterministic code and UI cards
  are built by the backend, so a prompt injection cannot put an invented price on screen.
- **Untrusted content is data.** Hidden comments and text addressed to the assistant are
  removed from pages before indexing, and studio checks block prices and absolute claims.
- **Personal data stays out of traces.** Spans record ids, rate cells, counts, flags and
  timing, not traveller text, and every value is redacted again before export.
- **Secrets** are generated locally by `scripts/bootstrap_env.py`, kept in a gitignored
  `.env`, and `MIRA_ENV=prod` refuses to start with development defaults.
- **Payments are simulated.** No card data is collected. Card details typed into the chat by mistake are masked as the message arrives, before
  anything is saved or sent to the model.

See [docs/architecture.md](docs/architecture.md#trust-boundaries) for the full list of
boundaries and controls.
Rate limits and request size caps are listed in
[docs/api.md](docs/api.md#rate-limits-and-size-caps), and rotating secrets is covered in
[docs/operations.md](docs/operations.md#rotating-secrets).
