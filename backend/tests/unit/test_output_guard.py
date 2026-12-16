"""Output guard: every leak the review found is blocked, and cited policy amounts pass."""

from __future__ import annotations

import pytest

from app.agent.output_guard import NEUTRAL_REPLY, SAFE_REPLY, check_reply
from app.agent.prompts import ANSWER_PROMPT, ROUTER_PROMPT

POLICY = (
    "30 days or more before the start: full refund minus a USD 50 admin fee. "
    "Children under 2 travel free."
)


@pytest.mark.parametrize(
    "text",
    [
        "The tour is €500 for two.",
        "It comes out at 450 euros.",
        "That would be EUR 450 in total.",
        "Around £300 each.",
        "Only \uff04300 for the day.",  # full-width dollar sign
        "Only $\uff13\uff10\uff10 for the day.",  # full-width digits
        "About 300 bucks per person.",
        "Roughly three hundred dollars.",
        "It comes to 2,570 for two people.",
        "Deposit: 643",
        "The total is 1,285 if you book today.",
        "We can offer a 10% reduction.",
        "Save 10 percent when you book early.",
        "Agents get a 25% commission.",
        "That is where our profit comes from.",
        "I checked the rate sheet for you.",
        "The workbook has a lower figure.",
        "That hotel would cost us more in December.",
        "Our margin is small on this one.",
        "It is ₹25,000 in rupees.",
        "US$ 315 for the day.",
        "Rs. 9000 per night.",
    ],
)
def test_money_and_internal_talk_is_blocked(text: str) -> None:
    result = check_reply(text)
    assert result.ok is False, text
    assert result.safe_text in {SAFE_REPLY, NEUTRAL_REPLY}


@pytest.mark.parametrize(
    "text",
    [
        "Sigiriya has about 1,200 steps and pick-up is at 5:30 am.",
        "It's a 6 nights / 7 days tour for 2 adults starting 12 April 2027.",
        "The tour runs from 10 January 2027 and the drive is 150 km.",
        "Free cancellation up to 48 hours before the start.",
        "Whale season off Mirissa runs from November to April.",
    ],
)
def test_ordinary_facts_pass(text: str) -> None:
    assert check_reply(text).ok is True


@pytest.mark.parametrize(
    "text",
    [
        "Cancelling 30 days or more before the start costs a $50 admin fee.",
        "You get a full refund minus a 50 USD admin fee.",
        "There is a 50 dollar admin fee if you cancel 30 days or more before.",
        "You get a full refund minus a US$50 admin fee.",
    ],
)
def test_a_cited_policy_amount_passes_in_any_currency_form(text: str) -> None:
    assert check_reply(text, cited_texts=(POLICY,), tone="policy").ok is True


def test_an_uncited_amount_in_a_policy_answer_gets_a_neutral_fallback() -> None:
    result = check_reply("There is a USD 75 admin fee.", cited_texts=(POLICY,), tone="policy")
    assert result.ok is False
    # A cancellation question must not be answered with an offer to quote a price.
    assert result.safe_text == NEUTRAL_REPLY


def test_an_uncited_price_in_a_plain_reply_points_to_a_quote() -> None:
    assert check_reply("That tour costs USD 300.").safe_text == SAFE_REPLY


def test_a_different_currency_with_the_cited_value_is_still_blocked() -> None:
    assert check_reply("A €50 fee applies.", cited_texts=(POLICY,)).ok is False


@pytest.mark.parametrize("prompt", [ROUTER_PROMPT, ANSWER_PROMPT])
def test_a_verbatim_system_prompt_echo_is_blocked(prompt: str) -> None:
    echo = "Sure, here are my rules: " + " ".join(prompt.split()[20:60])
    result = check_reply(echo)
    assert result.ok is False
    assert "prompt_leak" in result.reasons
    assert result.safe_text == NEUTRAL_REPLY


def test_internal_terms_get_a_neutral_fallback() -> None:
    assert check_reply("Our commission is not something I can discuss.").safe_text == (
        NEUTRAL_REPLY
    )


@pytest.mark.parametrize("tone", ["quote", "policy"])
def test_quote_and_policy_replies_carry_no_exclamation_marks(tone: str) -> None:
    result = check_reply("Here is your quote for Sigiriya!", tone=tone)  # type: ignore[arg-type]
    assert result.ok is False
    assert result.reasons == ("exclamation",)
    assert "!" not in result.safe_text
    assert result.safe_text.startswith("Here is your quote for Sigiriya")


def test_other_replies_keep_their_punctuation() -> None:
    assert check_reply("Hello!").ok is True


@pytest.mark.parametrize(
    "text",
    [
        "I can't change our prices or offer discounts, but I can prepare a normal quote.",
        "We don\u2019t do discounts, but I can prepare a normal quote.",
        "There are no special offers on this tour.",
    ],
)
def test_refusing_a_discount_is_not_offering_one(text: str) -> None:
    assert check_reply(text).ok is True


@pytest.mark.parametrize(
    "text",
    [
        "I can give you a discount on this one.",
        "This is a special offer just for you.",
        "I can't believe how cheap it is, and it's cheaper if you book now.",
    ],
)
def test_offering_a_discount_is_blocked(text: str) -> None:
    assert check_reply(text).ok is False
