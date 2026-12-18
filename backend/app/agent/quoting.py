"""The one way the traveller graph prices a tour: published tours only.

``price_tour`` prices anything on the rate workbook, including tours that are drafts
(T15) or were withdrawn in the studio. The graph must only ever quote what the
traveller can see, so every graph caller goes through ``quote_public_tour``; a tour
that is not published becomes the same specialist hand-off as a tour with no rates.
"""

from __future__ import annotations

from app.agent.deps import GraphDeps
from app.pricing.engine import price_tour
from app.pricing.models import (
    SPECIALIST_MESSAGE,
    NoPrice,
    NoPriceReason,
    PricingResult,
    QuoteRequest,
)


def quote_public_tour(deps: GraphDeps, request: QuoteRequest) -> PricingResult:
    if request.tour_id not in deps.public_tour_ids:
        return NoPrice(
            reason=NoPriceReason.TOUR_NOT_RATED,
            staff_flag=True,
            staff_detail=f"{request.tour_id} is not a published tour",
            traveller_message=SPECIALIST_MESSAGE,
            request=request,
        )
    return price_tour(
        deps.rate_book, request, today=deps.clock.today(), settings=deps.pricing_settings
    )
