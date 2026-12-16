"""Mira's fixed UI component catalogue and the A2UI v0.9 surfaces built from it.

Surfaces are built by backend code, never written by the model. Every component is a
Pydantic model with ``extra="forbid"``, so a payload with an unknown component, an
unexpected prop or a private field (cost, margin, notes) fails before it is sent.
The browser validates the same contract again with Zod before rendering.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

A2UI_VERSION = "v0.9"
CATALOG_ID = "https://ceylon-compass.example/a2ui/catalogs/mira/v1"
A2UI_OPERATIONS_KEY = "a2ui_operations"
_ID = r"^[a-z0-9][a-z0-9-]{0,63}$"
TOUR_ID = r"^T\d{2,3}$"
Accent = Literal["teal", "leaf", "sun", "sky", "coral"]
_PRIVATE_FIELD = re.compile(r"cost|margin|gross|profit|lkr|staff|internal|note", re.IGNORECASE)


class UIValidationError(ValueError):
    """A UI payload does not match the catalogue; it must not reach the browser."""


class _Component(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    id: str = Field(pattern=_ID)


class EventAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Literal[
        "select_tour", "submit_party", "request_quote", "book_quote", "retry", "send_enquiry"
    ]
    context: dict[str, str | int | bool] = Field(default_factory=dict, max_length=10)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event: EventAction


class TourCard(_Component):
    component: Literal["TourCard"] = "TourCard"
    tour_id: str = Field(alias="tourId", pattern=TOUR_ID)
    title: str = Field(min_length=1, max_length=120)
    duration: str = Field(max_length=40)
    category: str | None = Field(default=None, max_length=40)
    summary: str = Field(max_length=400)
    accent: Accent = "teal"
    source_id: str = Field(alias="sourceId", max_length=80)
    action: Action | None = None


class StatusMessage(_Component):
    component: Literal["StatusMessage"] = "StatusMessage"
    tone: Literal["info", "success", "warning", "error"]
    title: str = Field(max_length=80)
    body: str = Field(max_length=400)
    action_label: str | None = Field(default=None, alias="actionLabel", max_length=40)
    action: Action | None = None


class TravellerPicker(_Component):
    """Who is travelling and when. Submits a ``submit_party`` action with its values."""

    component: Literal["TravellerPicker"] = "TravellerPicker"
    title: str = Field(max_length=80)
    adults: int = Field(default=2, ge=1, le=20)
    child_ages: list[int] = Field(default_factory=list, alias="childAges", max_length=10)
    start_date: str | None = Field(default=None, alias="startDate", pattern=r"^\d{4}-\d{2}-\d{2}$")
    ask_date: bool = Field(default=True, alias="askDate")
    submit_label: str = Field(default="Continue", alias="submitLabel", max_length=30)


class PriceBreakdown(_Component):
    """A stored quote as the traveller may see it: price, deposit and balance only."""

    component: Literal["PriceBreakdown"] = "PriceBreakdown"
    quote_id: str = Field(alias="quoteId", pattern=r"^Q-[A-Z0-9]{6,20}$")
    tour_id: str = Field(alias="tourId", pattern=TOUR_ID)
    tour_name: str = Field(alias="tourName", max_length=120)
    start_date: str = Field(alias="startDate", pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(alias="endDate", pattern=r"^\d{4}-\d{2}-\d{2}$")
    travellers: str = Field(max_length=80)
    price_usd: int = Field(alias="priceUsd", gt=0)
    deposit_usd: int = Field(alias="depositUsd", gt=0)
    balance_usd: int = Field(alias="balanceUsd", ge=0)
    balance_due_date: str | None = Field(default=None, alias="balanceDueDate")
    payment_terms: Literal["full", "deposit"] = Field(alias="paymentTerms")
    year_inferred: bool = Field(default=False, alias="yearInferred")
    action: Action | None = None


class HandoffNotice(_Component):
    """No price can be shown: a specialist will confirm."""

    component: Literal["HandoffNotice"] = "HandoffNotice"
    title: str = Field(max_length=80)
    body: str = Field(max_length=400)
    reference: str | None = Field(default=None, pattern=r"^E-[A-Z0-9]{6,20}$")
    action_label: str | None = Field(default=None, alias="actionLabel", max_length=40)
    action: Action | None = None


class BookingForm(_Component):
    """Collects contact details and posts them straight to the checkout API (never the chat)."""

    component: Literal["BookingForm"] = "BookingForm"
    quote_id: str = Field(alias="quoteId", pattern=r"^Q-[A-Z0-9]{6,20}$")
    tour_name: str = Field(alias="tourName", max_length=120)
    pay_now_usd: int = Field(alias="payNowUsd", gt=0)
    payment_terms: Literal["full", "deposit"] = Field(alias="paymentTerms")


class ItineraryDay(_Component):
    """One day of a published tour's itinerary, exactly as the published page has it.

    Built only from a parsed day section of a public tour page: days are never invented,
    padded or merged. No action.
    """

    component: Literal["ItineraryDay"] = "ItineraryDay"
    tour_id: str = Field(alias="tourId", pattern=TOUR_ID)
    tour_name: str = Field(alias="tourName", min_length=1, max_length=120)
    day: int = Field(ge=1, le=30)
    title: str = Field(min_length=1, max_length=120)
    summary: str | None = Field(default=None, max_length=400)
    meals: str | None = Field(default=None, max_length=80)
    accommodation: str | None = Field(default=None, max_length=120)
    source_id: str = Field(alias="sourceId", max_length=80)


class SourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    source_id: str = Field(alias="sourceId", max_length=80)
    title: str = Field(max_length=120)
    section: str = Field(max_length=80)


class SourceCitation(_Component):
    """The published sections an answer is based on."""

    component: Literal["SourceCitation"] = "SourceCitation"
    sources: list[SourceRef] = Field(min_length=1, max_length=6)


AnyComponent = (
    TourCard
    | StatusMessage
    | TravellerPicker
    | PriceBreakdown
    | HandoffNotice
    | SourceCitation
    | BookingForm
    | ItineraryDay
)
CatalogComponent = Annotated[AnyComponent, Field(discriminator="component")]
_COMPONENT_ADAPTER: TypeAdapter[AnyComponent] = TypeAdapter(CatalogComponent)
COMPONENT_NAMES = frozenset(
    {
        "TourCard",
        "StatusMessage",
        "TravellerPicker",
        "PriceBreakdown",
        "HandoffNotice",
        "SourceCitation",
        "BookingForm",
        "ItineraryDay",
    }
)


def _component_json(component: BaseModel) -> dict[str, Any]:
    return component.model_dump(by_alias=True, exclude_none=True, mode="json")


def validate_component(payload: dict[str, Any]) -> AnyComponent:
    """Re-validate a serialised component against the catalogue (defence in depth)."""
    if payload.get("component") not in COMPONENT_NAMES:
        raise UIValidationError(f"unknown component {payload.get('component')!r}")
    leaked = [k for k in payload if _PRIVATE_FIELD.search(k)]
    if leaked:
        raise UIValidationError(f"private fields in UI payload: {leaked}")
    try:
        return _COMPONENT_ADAPTER.validate_python(payload)
    except ValidationError as exc:
        raise UIValidationError(str(exc)) from exc


def build_surface(surface_id: str, components: list[BaseModel]) -> dict[str, Any]:
    """Validate components and wrap them as A2UI v0.9 operations for the middleware."""
    if not re.fullmatch(_ID, surface_id):
        raise UIValidationError(f"invalid surface id {surface_id!r}")
    serialised = [_component_json(c) for c in components]
    ids = [c["id"] for c in serialised]
    if "root" not in ids:
        raise UIValidationError("a surface needs a component with id 'root'")
    if len(ids) != len(set(ids)):
        raise UIValidationError(f"duplicate component ids: {ids}")
    for payload in serialised:
        validate_component(payload)
    return {
        A2UI_OPERATIONS_KEY: [
            {
                "version": A2UI_VERSION,
                "createSurface": {"surfaceId": surface_id, "catalogId": CATALOG_ID},
            },
            {
                "version": A2UI_VERSION,
                "updateComponents": {"surfaceId": surface_id, "components": serialised},
            },
        ]
    }


def surface_json(surface_id: str, components: list[BaseModel]) -> str:
    return json.dumps(build_surface(surface_id, components), separators=(",", ":"))
