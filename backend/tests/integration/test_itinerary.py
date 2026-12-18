"""ItineraryDay: one card per published day section, built only from the published page."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.agent.nodes.answer import AnswerOutput, itinerary_days
from app.agent.router import Intent
from app.content.catalogue import Catalogue, load_catalogue
from app.llm.client import LLMFailure
from app.ui.catalog import build_surface, validate_component
from tests.support.agent_wire import Chat, Wire, components, errors, text
from tests.support.fake_llm import router_output

pytestmark = pytest.mark.dataset

ASK = "What is the day-by-day itinerary of the Cultural Triangle tour?"


@pytest.fixture(scope="module")
def catalogue(dataset_root: Path) -> Catalogue:
    return load_catalogue(dataset_root / "content")


def test_itinerary_cards_are_built_from_the_published_day_sections(catalogue: Catalogue) -> None:
    doc = catalogue.public_document("T09")
    assert doc is not None
    cards = itinerary_days(doc)
    sections = [s for s in doc.sections if s.day is not None]
    assert [c.day for c in cards] == [1, 2, 3, 4, 5, 6, 7]
    assert [c.source_id for c in cards] == [s.section_id for s in sections]
    assert [c.title for c in cards] == [s.day.title for s in sections if s.day]
    day2 = cards[1]
    assert (day2.tour_id, day2.tour_name) == ("T09", doc.title)
    assert day2.meals == "Breakfast, lunch, dinner"
    assert day2.accommodation == "Anuradhapura Heritage Lodge or similar"
    for card in cards:
        surface = build_surface(f"itinerary-t09-day-{card.day}", [card])
        for op in surface["a2ui_operations"]:
            for payload in op.get("updateComponents", {}).get("components", []):
                validate_component(payload)
        if card.summary:
            assert card.summary.rstrip("…") in "\n".join(s.text for s in sections)


def test_a_tour_page_without_day_sections_gives_no_cards(catalogue: Catalogue) -> None:
    doc = catalogue.public_document("T01")
    assert doc is not None
    assert itinerary_days(doc) == []  # nothing is padded or invented


def _answer(_text: str) -> AnswerOutput:
    return AnswerOutput(
        answerable=True,
        answer="The tour visits the ancient cities over seven days.",
        citations=["T09#overview"],
        show_tours=[],
    )


def _days(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return components(events, "ItineraryDay")


def test_an_itinerary_question_streams_one_card_per_day() -> None:
    wire = Wire(
        router={ASK: router_output(Intent.INFO, tour_id="T09", question=ASK)},
        answer=_answer,
    )
    events = Chat(wire).say(ASK)
    assert not errors(events)
    days = _days(events)
    assert [d["day"] for d in days] == [1, 2, 3, 4, 5, 6, 7]
    assert {d["tourId"] for d in days} == {"T09"}
    assert all(d["sourceId"].startswith("T09#") for d in days)
    assert "seven days" in text(events)  # the grounded answer comes first


def test_the_day_plan_is_shown_even_when_the_model_cannot_answer() -> None:
    wire = Wire(
        router={ASK: router_output(Intent.INFO, tour_id="T09", question=ASK)},
        answer=lambda _t: LLMFailure("timeout", "x"),
    )
    events = Chat(wire).say(ASK)
    assert not errors(events)
    assert len(_days(events)) == 7
    assert "as published" in text(events)


def test_a_draft_tour_never_gets_itinerary_cards() -> None:
    ask = "What is the day-by-day plan of the draft tour T15?"
    wire = Wire(
        router={ask: router_output(Intent.INFO, tour_id="T15", question=ask)},
        answer=lambda _t: LLMFailure("timeout", "x"),
    )
    events = Chat(wire).say(ask)
    assert not errors(events)
    assert not _days(events)


def test_a_general_question_gets_no_day_cards() -> None:
    ask = "Is the Cultural Triangle tour good for children?"
    wire = Wire(
        router={ask: router_output(Intent.INFO, tour_id="T09", question=ask)},
        answer=_answer,
    )
    assert not _days(Chat(wire).say(ask))
