"""The Mira MCP server: a thin protocol adapter over ``MiraTools``.

It runs over stdio for a local client (MCP Inspector, Claude Desktop, Claude Code), so
the caller is the local operating-system user; that principal scopes quote ownership
and idempotency keys. No traveller contact details are accepted by any tool.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Annotated, Any, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from app.mira_mcp.idempotency import IdempotencyConflictError
from app.mira_mcp.tools import (
    EnquiryResult,
    MiraTools,
    QuoteResult,
    SearchResult,
    ToolInputError,
    TripInput,
)

LOCAL_PRINCIPAL = "local"
T = TypeVar("T")

INSTRUCTIONS = (
    "Ceylon Compass Holidays tools. Use search_tours to find published tours and cite the "
    "returned source ids. Use get_quote for any price: never state a price that did not "
    "come from get_quote. Call create_enquiry only after the traveller explicitly agrees, "
    "with confirm=true and a fresh idempotency_key per enquiry (reuse it only to retry)."
)

TourId = Annotated[str, Field(pattern=r"^T\d{2,3}$", description="Tour id from search_tours")]
Adults = Annotated[int, Field(ge=0, le=40, description="Travellers aged 18 or over")]
ChildAges = Annotated[list[int], Field(max_length=20, description="Ages of under-18s")]


async def _guard[T](call: Awaitable[T]) -> T:
    """Turn caller mistakes into tool errors the client can show; never leak internals."""
    try:
        return await call
    except (ToolInputError, IdempotencyConflictError) as exc:
        raise ToolError(str(exc)) from exc


def build_server(
    tools: MiraTools,
    *,
    principal: str = LOCAL_PRINCIPAL,
    lifespan: Callable[[MCPServer[Any]], Any] | None = None,
) -> MCPServer[Any]:
    server: MCPServer[Any] = MCPServer(
        name="mira",
        title="Mira · Ceylon Compass Holidays",
        instructions=INSTRUCTIONS,
        version="0.1.0",
        lifespan=lifespan,
    )

    @server.tool(
        annotations=ToolAnnotations(title="Search published tours", read_only_hint=True,
                                    open_world_hint=False),
    )  # fmt: skip
    async def search_tours(
        query: Annotated[str, Field(min_length=1, max_length=200)],
        limit: Annotated[int, Field(ge=1, le=10)] = 5,
    ) -> SearchResult:
        """Find published Ceylon Compass tours matching a request. Each match carries the
        source ids of the sections it came from. No prices: use get_quote."""
        return await _guard(tools.search_tours(principal, query, limit))

    @server.tool(
        annotations=ToolAnnotations(title="Quote a tour", read_only_hint=False,
                                    idempotent_hint=False, open_world_hint=False),
    )  # fmt: skip
    async def get_quote(
        tour_id: TourId, start_date: date, adults: Adults, child_ages: ChildAges | None = None
    ) -> QuoteResult:
        """Price a published tour from the company's rate workbook, exactly as the website
        does. Returns a quote reference, or a message when no price can be given (for
        example a specialist must confirm the rates). The quote is saved for staff."""
        trip = TripInput(tour_id=tour_id, start_date=start_date, adults=adults,
                         child_ages=child_ages or [])  # fmt: skip
        return await _guard(tools.get_quote(principal, trip))

    @server.tool(
        annotations=ToolAnnotations(title="Send an enquiry to a specialist", read_only_hint=False,
                                    destructive_hint=False, idempotent_hint=True,
                                    open_world_hint=False),
    )  # fmt: skip
    async def create_enquiry(
        confirm: Annotated[bool, Field(description="True only after the traveller agreed")],
        idempotency_key: Annotated[str, Field(min_length=8, max_length=80)],
        quote_id: Annotated[str | None, Field(pattern=r"^Q-[A-Z0-9]{6,20}$")] = None,
        tour_id: TourId | None = None,
        start_date: date | None = None,
        adults: Adults | None = None,
        child_ages: ChildAges | None = None,
        note: Annotated[str | None, Field(max_length=500)] = None,
    ) -> EnquiryResult:
        """Ask a Ceylon Compass specialist to follow up, about a quote_id from get_quote or
        about a published tour and dates. Do not include names, emails or phone numbers.
        Retrying with the same idempotency_key returns the same reference."""
        trip = None
        if tour_id is not None or start_date is not None or adults is not None:
            if tour_id is None or start_date is None or adults is None:
                raise ToolError("Give tour_id, start_date and adults together.")
            trip = TripInput(tour_id=tour_id, start_date=start_date, adults=adults,
                             child_ages=child_ages or [])  # fmt: skip
        return await _guard(
            tools.create_enquiry(principal, confirm=confirm, idempotency_key=idempotency_key,
                                 quote_id=quote_id, trip=trip, note=note)
        )  # fmt: skip

    return server
