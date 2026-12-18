"""The A2UI catalogue: every component builds a valid surface; bad payloads never pass."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.ui.catalog import (
    A2UI_OPERATIONS_KEY,
    CATALOG_ID,
    COMPONENT_NAMES,
    Action,
    BookingForm,
    EventAction,
    HandoffNotice,
    ItineraryDay,
    PriceBreakdown,
    SourceCitation,
    SourceRef,
    StatusMessage,
    TourCard,
    TravellerPicker,
    UIValidationError,
    build_surface,
    validate_component,
)

EXAMPLES: list[BaseModel] = [
    TourCard(id="root", tour_id="T01", title="Sigiriya", duration="1 day", summary="A day tour.",
             source_id="T01#overview",
             action=Action(event=EventAction(name="select_tour", context={"tourId": "T01"}))),
    StatusMessage(id="root", tone="info", title="Working", body="One moment."),
    TravellerPicker(id="root", title="Who is travelling?"),
    PriceBreakdown(id="root", quote_id="Q-ABC123", tour_id="T01", tour_name="Sigiriya",
                   start_date="2027-01-10", end_date="2027-01-10", travellers="2 adults",
                   price_usd=315, deposit_usd=315, balance_usd=0, payment_terms="full"),
    HandoffNotice(id="root", title="A specialist will confirm", body="We'll be in touch.",
                  reference="E-ABC123"),
    SourceCitation(id="root", sources=[SourceRef(source_id="P03#infants", title="Children",
                                                 section="Infants")]),
    BookingForm(id="root", quote_id="Q-ABC123", tour_name="Sigiriya", pay_now_usd=315,
                payment_terms="full"),
    ItineraryDay(id="root", tour_id="T09", tour_name="Cultural Triangle", day=2,
                 title="Anuradhapura", summary="The sacred city by bicycle.",
                 meals="Breakfast, lunch, dinner", accommodation="Heritage Lodge or similar",
                 source_id="T09#day-2-anuradhapura"),
]  # fmt: skip


def test_every_component_builds_a_valid_surface() -> None:
    assert {type(c).__name__ for c in EXAMPLES} == COMPONENT_NAMES
    for component in EXAMPLES:
        surface = build_surface("s-1", [component])
        create, update = surface[A2UI_OPERATIONS_KEY]
        assert create["createSurface"]["catalogId"] == CATALOG_ID
        for payload in update["updateComponents"]["components"]:
            validate_component(payload)


def test_itinerary_day_contract_on_the_wire() -> None:
    payload = build_surface("itinerary-t09-day-2", [EXAMPLES[-1]])[A2UI_OPERATIONS_KEY][1]
    component = payload["updateComponents"]["components"][0]
    assert component == {
        "id": "root", "component": "ItineraryDay", "tourId": "T09",
        "tourName": "Cultural Triangle", "day": 2, "title": "Anuradhapura",
        "summary": "The sacred city by bicycle.", "meals": "Breakfast, lunch, dinner",
        "accommodation": "Heritage Lodge or similar", "sourceId": "T09#day-2-anuradhapura",
    }  # fmt: skip


@pytest.mark.parametrize("tour_id", ["T100", "T09"])
def test_tour_ids_have_two_or_three_digits(tour_id: str) -> None:
    for kind in ("TourCard", "PriceBreakdown", "ItineraryDay"):
        base = next(c for c in EXAMPLES if type(c).__name__ == kind)
        validate_component({**base.model_dump(by_alias=True, exclude_none=True), "tourId": tour_id})


@pytest.mark.parametrize(
    "payload",
    [
        {"id": "root", "component": "ItineraryDay", "tourId": "T1", "tourName": "x", "day": 1,
         "title": "x", "sourceId": "T1#d"},  # tour id too short
        {"id": "root", "component": "ItineraryDay", "tourId": "T1000", "tourName": "x", "day": 1,
         "title": "x", "sourceId": "T1#d"},  # tour id too long
        {"id": "root", "component": "ItineraryDay", "tourId": "T09", "tourName": "x", "day": 31,
         "title": "x", "sourceId": "T09#d"},  # day out of range
        {"id": "root", "component": "ItineraryDay", "tourId": "T09", "tourName": "x", "day": 1,
         "title": "", "sourceId": "T09#d"},  # empty title
        {"id": "root", "component": "ItineraryDay", "tourId": "T09", "tourName": "x", "day": 1,
         "title": "x", "sourceId": "T09#d", "action": {"event": {"name": "retry"}}},  # no action
        {"id": "root", "component": "ItineraryDay", "tourId": "T09", "tourName": "x", "day": 1,
         "title": "x", "sourceId": "T09#d", "meals": "m" * 81},
    ],
)  # fmt: skip
def test_bad_itinerary_days_are_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(UIValidationError):
        validate_component(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"id": "root", "component": "Markdown", "text": "<script>"},  # not in the catalogue
        {"id": "root", "component": "PriceBreakdown", "quoteId": "Q-ABC123", "costUsd": 220},
        {"id": "root", "component": "StatusMessage", "tone": "info", "title": "x", "body": "y",
         "staffNote": "margin 30%"},  # private field name
        {"id": "root", "component": "TourCard", "tourId": "T01", "title": "x", "duration": "1",
         "summary": "y", "sourceId": "T01", "price": 99},  # unknown prop
        {"id": "root", "component": "BookingForm", "quoteId": "Q-ABC123", "tourName": "x",
         "payNowUsd": 0, "paymentTerms": "full"},  # nothing to pay
        {"id": "Root!", "component": "StatusMessage", "tone": "info", "title": "x", "body": "y"},
    ],
)  # fmt: skip
def test_bad_payloads_never_reach_the_browser(payload: dict[str, Any]) -> None:
    with pytest.raises(UIValidationError):
        validate_component(payload)


def test_surface_rules() -> None:
    with pytest.raises(UIValidationError):
        build_surface("s-1", [StatusMessage(id="other", tone="info", title="x", body="y")])
    with pytest.raises(UIValidationError):
        build_surface("Bad Id", EXAMPLES[:1])
    with pytest.raises(ValidationError):
        EventAction(name="delete_everything")  # type: ignore[arg-type]


def test_every_catalogue_action_is_one_the_agent_handles() -> None:
    """No dead names: each action is emitted by a card and understood by intake."""
    from typing import get_args

    names = set(get_args(EventAction.model_fields["name"].annotation))
    assert names == {"select_tour", "submit_party", "book_quote", "retry", "send_enquiry"}
    with pytest.raises(ValidationError):
        EventAction(name="request_quote")  # type: ignore[arg-type]
