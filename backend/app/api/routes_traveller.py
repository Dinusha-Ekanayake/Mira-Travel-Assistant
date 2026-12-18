"""Traveller REST routes. Contact details arrive here directly, never through the chat.

Every route here acts for one visitor, so it needs the visitor id the web server
verified. Without one the request is refused (401) instead of falling back to a shared
anonymous owner that every caller would write to.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.booking.checkout import CheckoutRequest, CheckoutResult, CheckoutService
from app.observability.tracing import get_tracing
from app.security.context import verified_owner
from app.visitors.store import VisitorStore

router = APIRouter()


def _checkout_service(request: Request) -> CheckoutService:
    service: CheckoutService = request.app.state.checkout
    return service


def _visitors(request: Request) -> VisitorStore:
    store: VisitorStore = request.app.state.visitors
    return store


def require_visitor() -> str:
    owner = verified_owner()
    if owner is None:
        raise HTTPException(status_code=401, detail="visitor required")
    return owner


Visitor = Annotated[str, Depends(require_visitor)]


@router.post("/checkout", response_model=CheckoutResult)
async def checkout(
    body: CheckoutRequest, owner: Visitor, service: CheckoutService = Depends(_checkout_service)
) -> CheckoutResult:
    """Mock booking and payment for a quote the caller owns."""
    with get_tracing().span(
        "checkout", kind="tool", input={"quote_id": body.quote_id, "method": body.method}
    ) as span:
        result = await service.checkout(body, owner=owner)
        span.update(output={"status": result.status})  # never the contact details
    return result


class ConsentBody(BaseModel):
    consent: bool


class ConsentResult(BaseModel):
    consent: bool


@router.post("/visitor/consent", response_model=ConsentResult)
async def set_consent(
    body: ConsentBody, owner: Visitor, visitors: VisitorStore = Depends(_visitors)
) -> ConsentResult:
    """Opt in or out of using browsing history for recommendations (withdrawal deletes it)."""
    await visitors.set_consent(owner, body.consent)
    return ConsentResult(consent=body.consent)


@router.get("/visitor/consent", response_model=ConsentResult)
async def get_consent(owner: Visitor, visitors: VisitorStore = Depends(_visitors)) -> ConsentResult:
    """Whether this browser has opted in. Unknown visitors have not."""
    profile = await visitors.load(owner)
    return ConsentResult(consent=bool(profile and profile.consent_browsing))
