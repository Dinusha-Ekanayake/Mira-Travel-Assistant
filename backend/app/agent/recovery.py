"""Unexpected errors inside a turn: a friendly status card, reconciled writes, a safe retry.

Every graph node that can fail is wrapped. When one raises, the traveller gets the
public ``StatusMessage`` (tone ``error``) with a "Try again" button that sends the
``retry`` action, instead of a broken stream. The error itself stays in private logs
and the trace (its type only).

Writes are reconciled before any retry: the quote store is wrapped so the quotes and
enquiries a node saved before it failed are known. Those are recorded in the state as
this message's effects (``effects_human_id``, ``last_quote_id``), so retrying shows the
saved quote again instead of saving a second one. The failed turn's input is kept in
``failed_turn`` so ``retry`` re-runs exactly that request.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp

from app.agent.nodes.common import get_trip, show
from app.agent.state import MiraState
from app.agent.trip import trip_fingerprint
from app.booking.store import EnquiryKind, EnquiryStatus, QuoteStore, SavedEnquiry, SavedQuote
from app.observability.tracing import get_tracing
from app.pricing.models import StaffQuote
from app.ui.catalog import Action, EventAction, StatusMessage

logger = logging.getLogger("mira.agent")

ERROR_SURFACE = "turn-error"
ERROR_TITLE = "Something went wrong on our side"
ERROR_BODY = "I couldn't finish that just now. Your trip details are kept, so you can try again."
QUOTE_KEPT = " Your quote was saved and will be shown again."
RETRY_LABEL = "Try again"
# The input fields of a turn that ``retry`` restores (set by the input guard).
_TURN_INPUT = ("human_id", "text", "action", "too_long", "guard")


@dataclass
class Journal:
    """What one node run saved, in order."""

    writes: list[tuple[Literal["quote", "enquiry"], str]] = field(default_factory=list)

    @property
    def last_quote_id(self) -> str | None:
        quotes = [ref for kind, ref in self.writes if kind == "quote"]
        return quotes[-1] if quotes else None


_JOURNAL: ContextVar[Journal | None] = ContextVar("mira_turn_journal", default=None)


class JournalingStore:
    """A QuoteStore that notes each save in the running node's journal, if any."""

    def __init__(self, inner: QuoteStore) -> None:
        self.inner = inner

    @staticmethod
    def _note(kind: Literal["quote", "enquiry"], ref: str) -> None:
        journal = _JOURNAL.get()
        if journal is not None:
            journal.writes.append((kind, ref))

    async def save_quote(
        self, *, thread_ref: str, quote: StaffQuote, trace_id: str | None
    ) -> SavedQuote:
        saved = await self.inner.save_quote(thread_ref=thread_ref, quote=quote, trace_id=trace_id)
        self._note("quote", saved.quote_id)
        return saved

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
        saved = await self.inner.save_enquiry(
            thread_ref=thread_ref,
            kind=kind,
            reason=reason,
            staff_flag=staff_flag,
            summary=summary,
            trace_id=trace_id,
            quote_id=quote_id,
        )
        self._note("enquiry", saved.enquiry_id)
        return saved

    async def get_quote(self, quote_id: str, *, thread_ref: str) -> SavedQuote | None:
        return await self.inner.get_quote(quote_id, thread_ref=thread_ref)

    async def get_quote_for_staff(self, quote_id: str) -> SavedQuote | None:
        return await self.inner.get_quote_for_staff(quote_id)

    async def list_enquiries(
        self, *, status: EnquiryStatus | None = None, limit: int = 100
    ) -> list[SavedEnquiry]:
        return await self.inner.list_enquiries(status=status, limit=limit)

    async def get_enquiry(self, enquiry_id: str) -> SavedEnquiry | None:
        return await self.inner.get_enquiry(enquiry_id)

    async def quote_enquiry_id(self, quote_id: str) -> str | None:
        return await self.inner.quote_enquiry_id(quote_id)

    async def open_enquiry_ids(self, quote_id: str, *, reason: str) -> list[str]:
        return await self.inner.open_enquiry_ids(quote_id, reason=reason)

    async def add_note(self, enquiry_id: str, *, author: str, body: str) -> SavedEnquiry | None:
        return await self.inner.add_note(enquiry_id, author=author, body=body)

    async def set_status(
        self, enquiry_id: str, status: EnquiryStatus, *, actor: str
    ) -> SavedEnquiry | None:
        return await self.inner.set_status(enquiry_id, status, actor=actor)


def error_card(quote_kept: bool = False) -> StatusMessage:
    return StatusMessage(
        id="root",
        tone="error",
        title=ERROR_TITLE,
        body=ERROR_BODY + (QUOTE_KEPT if quote_kept else ""),
        action_label=RETRY_LABEL,
        action=Action(event=EventAction(name="retry")),
    )


def failed_turn(state: MiraState) -> dict[str, Any]:
    """The input to keep for ``retry``; a retry that failed again keeps the original."""
    turn = state.get("turn") or {}
    action = turn.get("action") or {}
    earlier = state.get("failed_turn")
    if action.get("name") == "retry" and earlier:
        return dict(earlier)
    return {key: turn.get(key) for key in _TURN_INPUT}


def guarded(name: str, node: Any) -> Any:
    """Run ``node``; on an unexpected error, reconcile its writes and show the error card."""

    async def run(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        journal = Journal()
        token = _JOURNAL.set(journal)
        try:
            result = await node(state, config)
        except GraphBubbleUp:
            raise  # LangGraph control flow (interrupts), not a failure
        except Exception as exc:
            return await _recover(name, exc, journal, state, config)
        finally:
            _JOURNAL.reset(token)
        return {**result, "failed_turn": None}

    run.__name__ = name
    return run


async def _recover(
    name: str, exc: Exception, journal: Journal, state: MiraState, config: RunnableConfig
) -> dict[str, Any]:
    logger.error(
        "node %s failed: %s (%d saved records kept)", name, type(exc).__name__, len(journal.writes)
    )
    with get_tracing().span("node_error", kind="guardrail", input={"node": name}) as span:
        span.update(
            output={"error": type(exc).__name__, "writes": [kind for kind, _ in journal.writes]},
            level="ERROR",
        )
    turn = state.get("turn") or {}
    update: dict[str, Any] = {"failed_turn": failed_turn(state)}
    if journal.writes:
        # Something was saved before the failure: this message's effects already exist,
        # so a retry must show them rather than save them again.
        if turn.get("human_id"):
            update["effects_human_id"] = turn["human_id"]
        if name == "pricing" or journal.last_quote_id is not None:
            update["priced_fingerprint"] = trip_fingerprint(get_trip(state))
        if journal.last_quote_id is not None:
            update["last_quote_id"] = journal.last_quote_id
    if name == "router":
        update["turn"] = {**turn, "crashed": True}
    update["messages"] = await show(
        ERROR_SURFACE, error_card(quote_kept=journal.last_quote_id is not None), config
    )
    return update
