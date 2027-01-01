"""PostgreSQL implementation of QuoteStore. All SQL is parameterised."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import resources
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.booking.store import (
    EnquiryKind,
    EnquiryStatus,
    Note,
    SavedEnquiry,
    SavedQuote,
    enquiry_from_quote,
    new_reference,
)
from app.pricing.models import StaffQuote

# Computed on read; storing them would make the strict model reject the row.
_COMPUTED = {"balance_usd"}


# Bump when schema.sql changes in a way older code must not run against.
SCHEMA_VERSION = 3
# Arbitrary, fixed advisory-lock id shared by every Mira process on the database.
SCHEMA_LOCK_ID = 0x4D495241  # "MIRA"


class SchemaVersionError(RuntimeError):
    """The database was migrated by a newer build than this one."""


@asynccontextmanager
async def schema_lock(pool: AsyncConnectionPool[Any]) -> AsyncIterator[None]:
    """Session-level advisory lock for startup steps that run on other connections
    (the LangGraph checkpointer's own migrations)."""
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (SCHEMA_LOCK_ID,))
        try:
            yield
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (SCHEMA_LOCK_ID,))


async def apply_schema(pool: AsyncConnectionPool[Any]) -> None:
    """Apply schema.sql in one transaction, one process at a time.

    The API and the MCP server both run this at startup. Without the lock two processes
    can interleave DDL (for example both dropping and re-adding the same constraint) and
    one fails to boot. The transaction-scoped lock is released at commit or rollback.
    """
    sql = resources.files("app.db").joinpath("schema.sql").read_text(encoding="utf-8")
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK_ID,))
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        row = await (
            await conn.execute("SELECT max(version) AS v FROM schema_migrations")
        ).fetchone()
        current = row["v"] if row and row["v"] is not None else 0
        if current > SCHEMA_VERSION:
            raise SchemaVersionError(
                f"database schema is version {current}, newer than this build "
                f"({SCHEMA_VERSION}); deploy the newer build"
            )
        # Trusted DDL shipped with the package. It holds several statements, so it must not
        # be sent as a prepared statement (the app pool prepares every query).
        await conn.execute(sql, prepare=False)
        await conn.execute(
            "INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING",
            (SCHEMA_VERSION,),
        )


def _quote_from_row(row: dict[str, Any]) -> SavedQuote:
    return SavedQuote(
        quote_id=row["quote_id"],
        thread_ref=row["thread_ref"],
        quote=StaffQuote.model_validate(
            {k: v for k, v in row["staff_quote"].items() if k not in _COMPUTED}
        ),
        trace_id=row["trace_id"],
        created_at=row["created_at"],
        enquiry_id=row.get("enquiry_id"),
    )


def _enquiry_from_row(
    row: dict[str, Any], notes: list[dict[str, Any]] | None = None
) -> SavedEnquiry:
    return SavedEnquiry(
        enquiry_id=row["enquiry_id"],
        thread_ref=row["thread_ref"],
        kind=row["kind"],
        reason=row["reason"],
        staff_flag=row["staff_flag"],
        summary=row["summary"],
        trace_id=row["trace_id"],
        created_at=row["created_at"],
        quote_id=row["quote_id"],
        status=row["status"],
        notes=tuple(Note(n["author"], n["body"], n["created_at"]) for n in notes or ()),
    )


_INSERT_ENQUIRY = """
    INSERT INTO enquiries (enquiry_id, thread_ref, kind, reason, staff_flag, summary,
                           trace_id, quote_id)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    RETURNING *
"""


class PgQuoteStore:
    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def save_quote(
        self, *, thread_ref: str, quote: StaffQuote, trace_id: str | None
    ) -> SavedQuote:
        quote_id, enquiry_id = new_reference("Q"), new_reference("E")
        async with self._pool.connection() as conn, conn.transaction():
            row = await (
                await conn.execute(
                    """
                INSERT INTO quotes (quote_id, thread_ref, tour_id, start_date, price_usd,
                                    deposit_usd, cost_usd, gross_profit_pct, staff_quote, trace_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                    (
                        quote_id,
                        thread_ref,
                        quote.request.tour_id,
                        quote.request.start_date,
                        quote.price_usd,
                        quote.deposit_usd,
                        quote.cost_usd,
                        quote.gross_profit_pct,
                        Jsonb(json.loads(quote.model_dump_json(exclude=_COMPUTED))),
                        trace_id,
                    ),
                )
            ).fetchone()
            await conn.execute(
                _INSERT_ENQUIRY,
                (
                    enquiry_id,
                    thread_ref,
                    "quote",
                    "quote_given",
                    False,
                    Jsonb(enquiry_from_quote(quote)),
                    trace_id,
                    quote_id,
                ),
            )
        assert row is not None
        return _quote_from_row({**row, "enquiry_id": enquiry_id})

    async def save_enquiry(
        self,
        *,
        thread_ref: str,
        kind: EnquiryKind,
        reason: str,
        staff_flag: bool,
        summary: dict[str, Any],
        trace_id: str | None,
        quote_id: str | None = None,
    ) -> SavedEnquiry:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    _INSERT_ENQUIRY,
                    (
                        new_reference("E"),
                        thread_ref,
                        kind,
                        reason,
                        staff_flag,
                        Jsonb(summary),
                        trace_id,
                        quote_id,
                    ),
                )
            ).fetchone()
        assert row is not None
        return _enquiry_from_row(row)

    async def get_quote(self, quote_id: str, *, thread_ref: str) -> SavedQuote | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM quotes WHERE quote_id = %s AND thread_ref = %s",
                    (quote_id, thread_ref),
                )
            ).fetchone()
        return _quote_from_row(row) if row else None

    async def get_quote_for_staff(self, quote_id: str) -> SavedQuote | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute("SELECT * FROM quotes WHERE quote_id = %s", (quote_id,))
            ).fetchone()
        return _quote_from_row(row) if row else None

    async def list_enquiries(
        self, *, status: EnquiryStatus | None = None, limit: int = 100
    ) -> list[SavedEnquiry]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                SELECT * FROM enquiries
                WHERE (%(status)s::text IS NULL OR status = %(status)s)
                ORDER BY created_at DESC LIMIT %(limit)s
                """,
                    {"status": status, "limit": max(1, min(limit, 500))},
                )
            ).fetchall()
        return [_enquiry_from_row(r) for r in rows]

    async def get_enquiry(self, enquiry_id: str) -> SavedEnquiry | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute("SELECT * FROM enquiries WHERE enquiry_id = %s", (enquiry_id,))
            ).fetchone()
            if row is None:
                return None
            notes = await (
                await conn.execute(
                    "SELECT author, body, created_at FROM enquiry_notes "
                    "WHERE enquiry_id = %s ORDER BY created_at",
                    (enquiry_id,),
                )
            ).fetchall()
        return _enquiry_from_row(row, notes)

    async def quote_enquiry_id(self, quote_id: str) -> str | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT enquiry_id FROM enquiries WHERE quote_id = %s AND kind = 'quote' "
                    "ORDER BY created_at LIMIT 1",
                    (quote_id,),
                )
            ).fetchone()
        return str(row["enquiry_id"]) if row else None

    async def open_enquiry_ids(self, quote_id: str, *, reason: str) -> list[str]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT enquiry_id FROM enquiries WHERE quote_id = %s AND reason = %s "
                    "AND status NOT IN ('won', 'lost') ORDER BY created_at",
                    (quote_id, reason),
                )
            ).fetchall()
        return [str(row["enquiry_id"]) for row in rows]

    async def add_note(self, enquiry_id: str, *, author: str, body: str) -> SavedEnquiry | None:
        async with self._pool.connection() as conn, conn.transaction():
            exists = await (
                await conn.execute("SELECT 1 FROM enquiries WHERE enquiry_id = %s", (enquiry_id,))
            ).fetchone()
            if not exists:
                return None
            await conn.execute(
                "INSERT INTO enquiry_notes (enquiry_id, author, body) VALUES (%s, %s, %s)",
                (enquiry_id, author, body),
            )
            await conn.execute(
                "UPDATE enquiries SET updated_at = now() WHERE enquiry_id = %s", (enquiry_id,)
            )
        return await self.get_enquiry(enquiry_id)

    async def set_status(
        self, enquiry_id: str, status: EnquiryStatus, *, actor: str
    ) -> SavedEnquiry | None:
        async with self._pool.connection() as conn, conn.transaction():
            row = await (
                await conn.execute(
                    "UPDATE enquiries SET status = %s, updated_at = now() "
                    "WHERE enquiry_id = %s RETURNING enquiry_id",
                    (status, enquiry_id),
                )
            ).fetchone()
            if row is None:
                return None
            await conn.execute(
                "INSERT INTO audit_events (actor, action, subject, detail) "
                "VALUES (%s, 'enquiry.status', %s, %s)",
                (actor, enquiry_id, Jsonb({"status": status})),
            )
        return await self.get_enquiry(enquiry_id)
