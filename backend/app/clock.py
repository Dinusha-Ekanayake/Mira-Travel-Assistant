"""Injectable booking clock, so "today" can be fixed for evaluations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

COMPANY_TZ = ZoneInfo("Asia/Colombo")


class Clock(Protocol):
    def today(self) -> date: ...


@dataclass(frozen=True)
class FixedClock:
    fixed: date

    def today(self) -> date:
        return self.fixed


class SystemClock:
    """Today's date in Sri Lanka, where the company quotes from."""

    def today(self) -> date:
        return datetime.now(COMPANY_TZ).date()


def clock_for(fixed: date | None) -> Clock:
    return FixedClock(fixed) if fixed is not None else SystemClock()
