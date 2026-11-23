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
]  # fmt: skip


def test_every_component_builds_a_valid_surface() -> None:
    assert {type(c).__name__ for c in EXAMPLES} == COMPONENT_NAMES
    for component in EXAMPLES:
        surface = build_surface("s-1", [component])
        create, update = surface[A2UI_OPERATIONS_KEY]
        assert create["createSurface"]["catalogId"] == CATALOG_ID
        for payload in update["updateComponents"]["components"]:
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
