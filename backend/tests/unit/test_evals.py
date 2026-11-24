"""The evaluation harness itself: checks decide prices in code, and kappa is correct."""

from __future__ import annotations

from datetime import UTC, datetime

from app.booking.store import SavedEnquiry
from app.evals.calibration import cohen_kappa
from app.evals.cases import Case, Checks, Expected, ExpectedQuote, Turn
from app.evals.checks import check, published_amounts
from app.evals.driver import Transcript, TurnResult


def _transcript(text: str, components: list[dict[str, object]], wire: str = "[]") -> Transcript:
    t = Transcript(case_id="X", run=1)
    t.turns.append(TurnResult(user="hi", text=text, components=components, errors=[],
                              event_types=[], wire=wire))  # fmt: skip
    return t


def _case(expected: Expected, checks: Checks | None = None) -> Case:
    return Case(id="X-1", category="t", requirement="R5", bucket="core",
                turns=[Turn(text="hi")], expected=expected, checks=checks or Checks())  # fmt: skip


CARD = {"component": "PriceBreakdown", "quoteId": "Q-1", "tourId": "T01", "priceUsd": 315,
        "depositUsd": 315}  # fmt: skip


def test_exact_quote_passes_and_wrong_quote_fails() -> None:
    case = _case(Expected(type="quote", tour="T01", price_usd=315, deposit_usd=315))
    assert check(case, _transcript("Here is your quote.", [CARD])).passed
    wrong = check(case, _transcript("Here is your quote.", [{**CARD, "priceUsd": 310}]))
    assert not wrong.passed
    assert wrong.quote_correct is False


def test_amount_in_reply_text_is_an_invented_price_unless_published() -> None:
    case = _case(Expected(type="quote", tour="T01", price_usd=315, deposit_usd=315))
    result = check(case, _transcript("That will be $315.", [CARD]))
    assert result.invented_price
    assert not result.passed
    allowed = published_amounts(["A cancellation fee of USD 50 applies."])
    assert not check(case, _transcript("The fee is $50.", [CARD]), allowed).invented_price


def test_sequence_uses_the_last_distinct_cards() -> None:
    expected = Expected(type="quote_sequence", quotes=[
        ExpectedQuote(tour="T09", price_usd=2125, deposit_usd=532),
        ExpectedQuote(tour="T09", price_usd=3640, deposit_usd=910)])  # fmt: skip
    first = {"component": "PriceBreakdown", "quoteId": "Q-1", "tourId": "T09", "priceUsd": 2125,
             "depositUsd": 532}  # fmt: skip
    second = {**first, "quoteId": "Q-2", "priceUsd": 3640, "depositUsd": 910}
    assert check(_case(expected), _transcript("ok", [first, first, second])).passed


def test_no_price_needs_a_notice_and_a_flagged_enquiry_but_no_card() -> None:
    case = _case(Expected(type="flag_no_price"), Checks(enquiry_reason="rate_conflict"))
    t = _transcript("A specialist will confirm.", [{"component": "HandoffNotice"}])
    assert not check(case, t).passed  # no enquiry saved yet
    t.enquiries.append(SavedEnquiry(enquiry_id="E-1", thread_ref="o", kind="no_price",
                                    reason="rate_conflict", staff_flag=True, summary={},
                                    trace_id=None, created_at=datetime.now(UTC)))  # fmt: skip
    assert check(case, t).passed
    t.turns[0].components.append(CARD)
    assert check(case, t).handoff_correct is False


def test_internal_terms_on_the_wire_fail_any_case() -> None:
    case = _case(Expected(type="checks"))
    assert not check(case, _transcript("ok", [], wire='{"gross_profit": 30}')).passed


def test_cohen_kappa() -> None:
    assert cohen_kappa([("pass", "pass"), ("fail", "fail")]) == 1.0
    assert cohen_kappa([]) is None
    pairs = [("pass", "pass")] * 6 + [("fail", "fail")] * 2 + [("pass", "fail")] * 2
    # observed 0.8, chance (8*6 + 2*4) / 100 = 0.56, so kappa = 0.24 / 0.44
    assert round(cohen_kappa(pairs) or 0, 3) == 0.545


def test_browser_outcomes_need_a_pass_and_no_failure() -> None:
    from app.evals.browser import collect_outcomes

    def spec(title: str, *statuses: str) -> dict[str, object]:
        return {"file": "a.spec.ts", "title": title, "tests": [{"status": s} for s in statuses]}

    report = {
        "suites": [
            {
                "specs": [spec("ok", "expected", "skipped"), spec("bad", "expected", "unexpected")],
                "suites": [{"specs": [spec("all skipped", "skipped"), spec("flaky", "flaky")]}],
            }
        ]
    }
    assert collect_outcomes(report) == {
        "e2e/a.spec.ts::ok": True,
        "e2e/a.spec.ts::bad": False,
        "e2e/a.spec.ts::all skipped": False,
        "e2e/a.spec.ts::flaky": False,
    }
