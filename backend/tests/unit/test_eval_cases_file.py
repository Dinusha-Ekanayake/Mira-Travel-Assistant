"""The case file itself: every named test exists, the counts the docs state, and the demo
case's expected price comes from the real pricing code."""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

import pytest

from app.config import DEFAULT_DATASET_ROOT, REPO_ROOT
from app.evals.cases import Case, load_cases
from app.evals.runner import BACKEND_ROOT, BOOKING_DATE
from app.pricing.engine import price_tour
from app.pricing.models import Party, QuoteRequest, StaffQuote
from app.pricing.overrides import load_overrides
from app.rates.models import RateBook

CASES_FILE = REPO_ROOT / "evals" / "cases.jsonl"
SEED_FILE = DEFAULT_DATASET_ROOT / "evals" / "eval_seed.jsonl"
EXAMPLE_OVERRIDES = REPO_ROOT / "config" / "pricing_overrides.example.yaml"


@pytest.fixture(scope="module")
def cases() -> list[Case]:
    return load_cases(SEED_FILE, CASES_FILE)


def _defined_tests(path: Path) -> set[str]:
    """'test_x' and 'TestClass::test_x' (nested classes too) defined in a test module."""
    found: set[str] = set()

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name.startswith("test"):
                    found.add(prefix + node.name)
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                visit(node.body, f"{prefix}{node.name}::")

    visit(ast.parse(path.read_text(encoding="utf-8")).body, "")
    return found


# The case file ----------------------------------------------------------------------------


@pytest.mark.dataset
def test_every_pytest_node_named_by_a_case_exists(cases: list[Case]) -> None:
    missing: list[str] = []
    for case in cases:
        for node in case.pytest:
            module, _, name = node.partition("::")
            path = BACKEND_ROOT / module
            if not path.is_file() or name.split("[", 1)[0] not in _defined_tests(path):
                missing.append(f"{case.id}: {node}")
    assert not missing, "cases name tests that do not exist:\n" + "\n".join(missing)


@pytest.mark.dataset
def test_case_file_shape_and_counts(cases: list[Case]) -> None:
    """The counts docs/testing.md states; update both together."""
    added = [c for c in cases if c.bucket != "seed"]
    assert len(cases) == 92
    assert len(added) == 75
    assert sum(c.mode == "chat" and c.status == "active" for c in cases) == 51
    assert sum(c.mode == "pytest" and c.status == "active" for c in cases) == 36
    assert sum(c.mode == "playwright" for c in cases) == 2
    assert sum(c.status == "planned" for c in cases) == 3
    assert [c.id for c in cases if c.pricing_overrides] == ["DEMO-DAY-MARGIN-25"]
    for planned in ("ROUTE-SIMPLE", "ROUTE-COMPLEX"):
        case = next(c for c in cases if c.id == planned)
        assert case.status == "planned"
        assert case.note is not None
        assert "--model-" in case.note


@pytest.mark.dataset
def test_demo_case_expects_what_the_pricing_engine_gives_under_the_example_overrides(
    cases: list[Case], rate_book: RateBook
) -> None:
    demo = next(c for c in cases if c.id == "DEMO-DAY-MARGIN-25")
    s02 = next(c for c in cases if c.id == "S02")
    assert demo.turns == s02.turns  # the baseline S02 conversation, under the override
    overrides = load_overrides(EXAMPLE_OVERRIDES, env="demo")
    assert overrides == demo.needs_overrides
    assert overrides.changed_keys() == ["day_tour_margin"]
    request = QuoteRequest(tour_id="T01", start_date=date(2027, 1, 10), party=Party(adults=2))
    baseline = price_tour(rate_book, request, today=BOOKING_DATE)
    demo_quote = price_tour(
        rate_book, request, today=BOOKING_DATE, settings=overrides.apply(rate_book.settings)
    )
    assert isinstance(baseline, StaffQuote)
    assert isinstance(demo_quote, StaffQuote)
    assert s02.expected is not None
    assert demo.expected is not None
    assert (baseline.price_usd, baseline.deposit_usd) == (
        s02.expected.price_usd,
        s02.expected.deposit_usd,
    )
    assert (demo_quote.price_usd, demo_quote.deposit_usd) == (
        demo.expected.price_usd,
        demo.expected.deposit_usd,
    )
    assert demo.expected.price_usd == 295  # the plan's independent hand calculation
