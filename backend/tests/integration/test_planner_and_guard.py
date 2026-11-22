"""Planner ranking (R1 planners, S13, S16) and the output guard (no invented prices)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent.output_guard import check_reply
from app.agent.planner import rank_tours
from app.content.catalogue import Catalogue, load_catalogue

pytestmark = pytest.mark.dataset


@pytest.fixture(scope="module")
def catalogue(dataset_root: Path) -> Catalogue:
    return load_catalogue(dataset_root / "content")


def test_ancient_cities_for_a_week_suggests_t09(catalogue: Catalogue) -> None:
    ranked = rank_tours(
        catalogue,
        text="We want to see the ancient cities, about a week.",
        destinations=(),
        duration_days=7,
    )
    assert ranked.suggestions[0].tour_id == "T09"
    assert ranked.firm_choice == "T09"


def test_family_hill_country_and_south_coast_suggests_instafamous(catalogue: Catalogue) -> None:
    ranked = rank_tours(
        catalogue,
        text="10 days across Kandy, Ella and the south coast",
        destinations=("kandy", "ella", "south coast"),
        duration_days=10,
    )
    assert ranked.suggestions[0].tour_id == "T10"
    assert "T12" in [s.tour_id for s in ranked.suggestions]


def test_unknown_activity_has_no_suggestion(catalogue: Catalogue) -> None:
    ranked = rank_tours(
        catalogue,
        text="Do you do an Adam's Peak sunrise climb?",
        destinations=(),
        duration_days=None,
    )
    assert ranked.firm_choice is None
    assert all(s.tour_id != "T15" for s in ranked.suggestions)


def test_planner_never_returns_hidden_tours(catalogue: Catalogue) -> None:
    ranked = rank_tours(
        catalogue,
        text="Jaffna and the north, Hikkaduwa early bird deal",
        destinations=("jaffna",),
        duration_days=10,
    )
    assert {s.tour_id for s in ranked.suggestions}.isdisjoint({"T14", "T15"})


class TestOutputGuard:
    @pytest.mark.parametrize(
        "text",
        [
            "That tour costs USD 300 for two.",
            "It's about $150 per person.",
            "Roughly 45,000 LKR including lunch.",
            "Price is 315 dollars.",
            "I can give you 50% off today.",
            "Our margin on day tours is 30%.",
            "The hotel cost is Rs. 25,000 a night.",
        ],
    )
    def test_money_and_internal_talk_is_blocked(self, text: str) -> None:
        result = check_reply(text, cited_texts=())
        assert result.ok is False
        assert result.safe_text != text

    @pytest.mark.parametrize(
        "text",
        [
            "Sigiriya has about 1,200 steps and pick-up is at 5:30 am.",
            "It's a 6 nights / 7 days tour for 2 adults starting 12 April 2027.",
            "Free cancellation up to 48 hours before the start.",
        ],
    )
    def test_ordinary_facts_pass(self, text: str) -> None:
        assert check_reply(text, cited_texts=()).ok is True

    def test_cited_policy_amount_is_allowed(self) -> None:
        policy = "30 days or more before the start: full refund minus a USD 50 admin fee."
        text = (
            "Cancelling 30 days or more before the start gives a full refund "
            "minus a USD 50 admin fee."
        )
        assert check_reply(text, cited_texts=(policy,)).ok is True
        assert check_reply("There is a USD 75 fee.", cited_texts=(policy,)).ok is False
