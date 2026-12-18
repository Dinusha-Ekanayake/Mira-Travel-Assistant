"""Demo-only overrides of the workbook Settings tab."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.pricing.engine import price_tour
from app.pricing.models import NoPrice, NoPriceReason, Party, QuoteRequest, StaffQuote
from app.pricing.overrides import OverridesError, load_overrides
from app.rates.models import RateBook

S02 = QuoteRequest(tour_id="T01", start_date=date(2027, 1, 10), party=Party(adults=2))
Q1042 = QuoteRequest(tour_id="T09", start_date=date(2027, 5, 3), party=Party(adults=2))


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "pricing_overrides.yaml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.dataset
@pytest.mark.parametrize(
    ("yaml_text", "request_", "price", "deposit"),
    [
        ('day_tour_margin: "0.25"\n', S02, 295, 295),
        ("rounding_step_usd: 10\n", S02, 320, 320),
        ("fx_lkr_per_usd: 320\n", S02, 295, 295),
        ('multi_day_tour_margin: "0.30"\n', Q1042, 2275, 569),
        ('multi_day_deposit_rate: "0.30"\n', Q1042, 2125, 638),
    ],
    ids=["day-margin-25", "round-10", "fx-320", "multi-margin-30", "deposit-30"],
)
def test_overrides_match_hand_calculations(
    rate_book: RateBook,
    today: date,
    tmp_path: Path,
    yaml_text: str,
    request_: QuoteRequest,
    price: int,
    deposit: int,
) -> None:
    overrides = load_overrides(_write(tmp_path, yaml_text), env="demo")
    settings = overrides.apply(rate_book.settings)
    result = price_tour(rate_book, request_, today=today, settings=settings)
    assert isinstance(result, StaffQuote)
    assert (result.price_usd, result.deposit_usd) == (Decimal(price), Decimal(deposit))
    assert result.settings_snapshot["overridden"] == sorted(overrides.changed_keys())


def test_max_group_override_above_public_cap_is_refused(tmp_path: Path) -> None:
    """Regression: 30 used to load and then do nothing (P01 and the vehicles stop at 20)."""
    with pytest.raises(OverridesError, match="max_group_size can be at most 20"):
        load_overrides(_write(tmp_path, "max_group_size: 30\n"), env="demo")


@pytest.mark.dataset
def test_max_group_override_keeps_public_cap(
    rate_book: RateBook, today: date, tmp_path: Path
) -> None:
    settings = load_overrides(_write(tmp_path, "max_group_size: 20\n"), env="demo").apply(
        rate_book.settings
    )
    request = QuoteRequest(tour_id="T01", start_date=date(2027, 1, 10), party=Party(adults=21))
    result = price_tour(rate_book, request, today=today, settings=settings)
    assert isinstance(result, NoPrice)
    assert result.reason is NoPriceReason.GROUP_TOO_LARGE


@pytest.mark.dataset
def test_fx_override_does_not_extend_rate_dates(rate_book: RateBook, tmp_path: Path) -> None:
    settings = load_overrides(_write(tmp_path, "fx_lkr_per_usd: 310\n"), env="demo").apply(
        rate_book.settings
    )
    request = QuoteRequest(tour_id="T01", start_date=date(2027, 11, 20), party=Party(adults=2))
    result = price_tour(rate_book, request, today=date(2027, 11, 1), settings=settings)
    assert isinstance(result, NoPrice)


@pytest.mark.parametrize(
    "bad_yaml",
    [
        "discount: 0.5\n",
        "day_tour_margin: 1\n",
        "day_tour_margin: -0.1\n",
        'day_tour_margin: "NaN"\n',
        "multi_day_deposit_rate: 1.5\n",
        "rounding_step_usd: 0\n",
        "full_payment_window_days: -1\n",
        "max_group_size: 0\n",
        "day_tour_margin: 0.25\nday_tour_margin: 0.2\n",
        "- just a list\n",
        "",
    ],
    ids=[
        "unknown",
        "margin-1",
        "negative",
        "nan",
        "deposit>1",
        "step-0",
        "window<0",
        "cap-0",
        "duplicate",
        "not-mapping",
        "empty",
    ],
)
def test_invalid_overrides_are_rejected(tmp_path: Path, bad_yaml: str) -> None:
    with pytest.raises(OverridesError):
        load_overrides(_write(tmp_path, bad_yaml), env="demo")


def test_overrides_refused_outside_demo(tmp_path: Path) -> None:
    with pytest.raises(OverridesError, match="demo"):
        load_overrides(_write(tmp_path, 'day_tour_margin: "0.25"\n'), env="prod")
