"""Demo-only overrides of the workbook Settings tab (for the live pricing-rule demo).

Overrides are refused outside ``MIRA_ENV=demo``, may only touch seven known keys, and
cannot extend rate validity: FX changes the conversion, not the dates rates apply to.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.pricing.models import PUBLIC_BOOKING_CAP
from app.rates.models import RateSettings


class OverridesError(ValueError):
    """The override file is not allowed, unreadable or invalid."""


_INT_TAG = "tag:yaml.org,2002:int"
_FLOAT_TAG = "tag:yaml.org,2002:float"


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader with plain-decimal numbers only and duplicate keys rejected.

    YAML 1.1 would read ``1:30`` as 90 and ``0x1F`` as 31; here they stay strings and
    fail validation instead of becoming a silent, surprising value.
    """

    # PyYAML reads this per class; the stubs declare it as an instance attribute.
    yaml_implicit_resolvers = {  # noqa: RUF012
        first: [(tag, rx) for tag, rx in resolvers if tag not in {_INT_TAG, _FLOAT_TAG}]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


_StrictLoader.add_implicit_resolver(_INT_TAG, re.compile(r"^[-+]?[0-9]+$"), list("-+0123456789"))
_StrictLoader.add_implicit_resolver(
    _FLOAT_TAG, re.compile(r"^[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+)$"), list("-+0123456789.")
)


def _construct_unique_mapping(loader: _StrictLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str):
            raise OverridesError(f"setting names must be text, got {key!r}")
        if key in mapping:
            raise OverridesError(f"duplicate key {key!r} on line {key_node.start_mark.line + 1}")
        mapping[key] = loader.construct_object(value_node)
    return mapping


_StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


class PricingOverrides(BaseModel):
    """Seven Settings-tab values, each with a sane range for a live demo."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    day_tour_margin: Decimal | None = Field(default=None, ge=0, le=Decimal("0.9"))
    multi_day_tour_margin: Decimal | None = Field(default=None, ge=0, le=Decimal("0.9"))
    multi_day_deposit_rate: Decimal | None = Field(default=None, gt=0, le=1)
    rounding_step_usd: Decimal | None = Field(default=None, ge=Decimal("0.01"), le=100)
    fx_lkr_per_usd: Decimal | None = Field(default=None, ge=1, le=10_000)
    full_payment_window_days: int | None = Field(default=None, ge=0, le=365)
    # The public booking cap (P01) and the vehicle bands both stop at 20, so a larger
    # value would change nothing; it is refused rather than silently ignored.
    max_group_size: int | None = Field(default=None, ge=1)

    @field_validator("*", mode="before")
    @classmethod
    def _plain_numbers_only(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            raise ValueError(f"expected a number, got {value!r}")
        if isinstance(value, float):
            return str(value)  # keep the written digits: 0.25 stays exactly 0.25
        if isinstance(value, str):
            try:
                if not Decimal(value).is_finite():
                    raise ValueError("value must be finite")
            except ArithmeticError as exc:
                raise ValueError(f"not a number: {value!r}") from exc
        return value

    @field_validator("max_group_size")
    @classmethod
    def _within_public_cap(cls, value: int | None) -> int | None:
        if value is not None and value > PUBLIC_BOOKING_CAP:
            raise ValueError(
                f"max_group_size can be at most {PUBLIC_BOOKING_CAP}: the public booking cap "
                f"(policy P01) and the vehicle bands stop at {PUBLIC_BOOKING_CAP} travellers, "
                "so a larger value would have no effect"
            )
        return value

    def changed_keys(self) -> list[str]:
        return [k for k, v in self.model_dump().items() if v is not None]

    def apply(self, settings: RateSettings) -> RateSettings:
        changes = {k: v for k, v in self.model_dump().items() if v is not None}
        return settings.model_copy(update={**changes, "overridden": tuple(sorted(changes))})


def load_overrides(path: Path, *, env: str) -> PricingOverrides:
    if env != "demo":
        raise OverridesError(f"pricing overrides are only allowed when MIRA_ENV=demo (got {env!r})")
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_StrictLoader)  # noqa: S506
    except OverridesError:
        raise
    except (OSError, yaml.YAMLError, TypeError) as exc:
        raise OverridesError(f"cannot read overrides {path}: {exc}") from exc
    if not isinstance(data, dict) or not data:
        raise OverridesError("overrides must be a non-empty mapping of setting names to values")
    try:
        return PricingOverrides.model_validate(data)
    except ValidationError as exc:
        raise OverridesError(f"invalid overrides: {exc}") from exc
