"""Which cases a run plays: id, tag and requirement filters, plus the demo-only rule.

A case that needs demo pricing overrides runs only when exactly those overrides are
active, so it never fails a baseline run. Under active overrides, chat cases that pin a
baseline workbook price are skipped instead: their expected amounts assume the workbook
settings, and showing them as failures would be misleading.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.evals.cases import Case
from app.pricing.overrides import PricingOverrides

BASELINE_PRICE_TYPES = {"quote", "quote_sequence"}


@dataclass
class Selection:
    run: list[Case] = field(default_factory=list)  # active cases to play
    planned: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)  # case id -> reason


def describe(overrides: PricingOverrides) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(overrides.model_dump(exclude_none=True).items()))


def select_cases(
    cases: list[Case],
    *,
    ids: set[str] | None = None,
    tags: set[str] | None = None,
    requirement: str | None = None,
    overrides: PricingOverrides | None = None,
) -> Selection:
    """Filter by ids (any of), tags (any of; a category counts as a tag) and requirement.

    Raises ``ValueError`` for a requested id that is not a case, so a typo never turns
    into an empty, green run.
    """
    if ids:
        unknown = sorted(ids - {c.id for c in cases})
        if unknown:
            raise ValueError(f"unknown case ids: {', '.join(unknown)}")
        cases = [c for c in cases if c.id in ids]
    if tags:
        wanted = {t.lower() for t in tags}
        cases = [c for c in cases if c.all_tags & wanted]
    if requirement:
        cases = [c for c in cases if c.requirement == requirement]
    selection = Selection()
    for case in cases:
        if case.status == "planned":
            selection.planned.append(case.id)
            continue
        needed = case.needs_overrides
        if needed is not None and needed != overrides:
            selection.skipped[case.id] = (
                f"demo case: runs only with --pricing-overrides setting {describe(needed)}"
            )
            continue
        if (
            overrides is not None
            and needed is None
            and case.mode == "chat"
            and case.expected is not None
            and case.expected.type in BASELINE_PRICE_TYPES
        ):
            selection.skipped[case.id] = (
                "expects the workbook baseline price; not comparable under demo pricing overrides"
            )
            continue
        selection.run.append(case)
    return selection
