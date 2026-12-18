-- Mira operational schema. Idempotent: applied at API and MCP startup, one process at a
-- time (advisory lock in app/booking/pg_store.apply_schema).
-- Staff-only data (costs, margins, notes) lives here and never in browser-bound state.

CREATE TABLE IF NOT EXISTS quotes (
    quote_id          TEXT PRIMARY KEY,
    thread_ref        TEXT NOT NULL,
    tour_id           TEXT NOT NULL,
    start_date        DATE NOT NULL,
    price_usd         NUMERIC(12, 2) NOT NULL CHECK (price_usd > 0),
    deposit_usd       NUMERIC(12, 2) NOT NULL CHECK (deposit_usd > 0),
    cost_usd          NUMERIC(12, 2) NOT NULL,
    gross_profit_pct  NUMERIC(6, 2) NOT NULL,
    staff_quote       JSONB NOT NULL,
    trace_id          TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS quotes_thread_idx ON quotes (thread_ref, created_at DESC);

CREATE TABLE IF NOT EXISTS enquiries (
    enquiry_id   TEXT PRIMARY KEY,
    thread_ref   TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('quote', 'no_price', 'custom_trip', 'not_in_catalogue', 'booking_help', 'question')),
    reason       TEXT NOT NULL,
    staff_flag   BOOLEAN NOT NULL,
    summary      JSONB NOT NULL,
    trace_id     TEXT,
    quote_id     TEXT REFERENCES quotes (quote_id),
    status       TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'contacted', 'quoted', 'won', 'lost')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS enquiries_status_idx ON enquiries (status, created_at DESC);

CREATE TABLE IF NOT EXISTS enquiry_notes (
    note_id      BIGSERIAL PRIMARY KEY,
    enquiry_id   TEXT NOT NULL REFERENCES enquiries (enquiry_id),
    author       TEXT NOT NULL,
    body         TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 2000),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Mock checkout: explicit states and idempotency keys so a retry never charges twice.
CREATE TABLE IF NOT EXISTS checkouts (
    checkout_id      TEXT PRIMARY KEY,
    quote_id         TEXT NOT NULL REFERENCES quotes (quote_id),
    thread_ref       TEXT NOT NULL,
    idempotency_key  TEXT NOT NULL UNIQUE,
    payment_state    TEXT NOT NULL CHECK (payment_state IN ('pending', 'paid', 'declined')),
    booking_state    TEXT NOT NULL CHECK (booking_state IN ('pending', 'confirmed', 'failed')),
    amount_usd       NUMERIC(12, 2) NOT NULL,
    booking_ref      TEXT,
    attempts         INT NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Returning visitors: what Mira already knows, keyed by an opaque visitor reference.
CREATE TABLE IF NOT EXISTS visitors (
    visitor_ref        TEXT PRIMARY KEY,
    trip               JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_quote_id      TEXT REFERENCES quotes (quote_id),
    consent_browsing   BOOLEAN NOT NULL DEFAULT false,
    browsing           JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Content studio: drafts and approved revisions with an audit trail.
CREATE TABLE IF NOT EXISTS content_revisions (
    revision_id   TEXT PRIMARY KEY,
    doc_id        TEXT NOT NULL,
    version       INT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('draft', 'rejected', 'published', 'superseded')),
    markdown      TEXT NOT NULL,
    command       TEXT NOT NULL,
    checks        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by    TEXT NOT NULL,
    reviewed_by   TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at   TIMESTAMPTZ,
    UNIQUE (doc_id, version)
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id    BIGSERIAL PRIMARY KEY,
    actor       TEXT NOT NULL,
    action      TEXT NOT NULL,
    subject     TEXT NOT NULL,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Conversation threads bound to the browser that created them.
CREATE TABLE IF NOT EXISTS thread_owners (
    thread_id   TEXT PRIMARY KEY,
    owner_ref   TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE checkouts ADD COLUMN IF NOT EXISTS contact JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE checkouts ADD COLUMN IF NOT EXISTS method TEXT NOT NULL DEFAULT 'test-approve';

-- Content studio v2: an explicit review pause, review notes and rollback provenance.
ALTER TABLE content_revisions DROP COLUMN IF EXISTS command;
ALTER TABLE content_revisions DROP CONSTRAINT IF EXISTS content_revisions_status_check;
ALTER TABLE content_revisions ADD CONSTRAINT content_revisions_status_check
    CHECK (status IN ('draft', 'in_review', 'published', 'superseded', 'rejected'));
ALTER TABLE content_revisions ADD COLUMN IF NOT EXISTS review_note TEXT;
ALTER TABLE content_revisions ADD COLUMN IF NOT EXISTS restored_from TEXT;
-- The live revision an edit was drafted from (NULL for a new page): approve() refuses
-- to publish over a page that changed since.
ALTER TABLE content_revisions ADD COLUMN IF NOT EXISTS base_revision_id TEXT;
-- At most one live revision per document.
CREATE UNIQUE INDEX IF NOT EXISTS content_revisions_one_live
    ON content_revisions (doc_id) WHERE status = 'published';
CREATE INDEX IF NOT EXISTS audit_events_subject_idx ON audit_events (subject, created_at DESC);

-- Mira MCP: idempotency keys for state-changing tool calls, scoped by caller.
CREATE TABLE IF NOT EXISTS mcp_requests (
    principal     TEXT NOT NULL,
    idem_key      TEXT NOT NULL,
    request_hash  TEXT NOT NULL,
    result        JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (principal, idem_key)
);

-- Hardening (schema version 2) ------------------------------------------------------

-- Lookups by quote and by enquiry.
CREATE INDEX IF NOT EXISTS checkouts_quote_idx ON checkouts (quote_id);
CREATE INDEX IF NOT EXISTS enquiries_quote_idx ON enquiries (quote_id);
CREATE INDEX IF NOT EXISTS enquiry_notes_enquiry_idx ON enquiry_notes (enquiry_id, created_at);

-- Only the three mock payment outcomes exist. NOT VALID: older rows are not rescanned.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'checkouts_method_check' AND conrelid = 'checkouts'::regclass
    ) THEN
        ALTER TABLE checkouts ADD CONSTRAINT checkouts_method_check
            CHECK (method IN ('test-approve', 'test-decline', 'test-booking-fails')) NOT VALID;
    END IF;
END $$;

-- At most one open (pending or paid) payment per quote, whatever idempotency key the
-- browser sends: a second payment for the same quote is impossible, not just unlikely.
-- A database that already holds such duplicates keeps working (the application checks
-- too) and is reported, rather than refusing to start.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM checkouts WHERE payment_state IN ('pending', 'paid')
        GROUP BY quote_id HAVING count(*) > 1
    ) THEN
        RAISE WARNING 'checkouts holds several open payments for one quote; '
            'resolve them so checkouts_one_open_payment can be created';
    ELSE
        CREATE UNIQUE INDEX IF NOT EXISTS checkouts_one_open_payment
            ON checkouts (quote_id) WHERE payment_state IN ('pending', 'paid');
    END IF;
END $$;

-- Staff sessions: signing out deletes the row, so a copied cookie stops working.
CREATE TABLE IF NOT EXISTS staff_sessions (
    session_id      TEXT PRIMARY KEY,
    username        TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('agent', 'approver')),
    credential_tag  TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS staff_sessions_expiry_idx ON staff_sessions (expires_at);
