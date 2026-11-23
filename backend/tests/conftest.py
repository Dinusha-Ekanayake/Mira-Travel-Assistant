"""Shared fixtures. The supplied dataset is read in place and never modified."""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import date
from pathlib import Path

import pytest

# Tests are hermetic: never trace to a local Langfuse or use a local database,
# whatever the developer's .env contains.
os.environ["MIRA_TRACING"] = "false"

# psycopg's async driver cannot use the default Proactor loop on Windows.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
os.environ.pop("MIRA_DATABASE_URL", None)

from app.config import DEFAULT_DATASET_ROOT
from app.rates.loader import load_rate_book
from app.rates.models import RateBook

# The brief's expected results assume this booking date.
EVAL_TODAY = date(2026, 11, 19)


@pytest.fixture(scope="session")
def dataset_root() -> Path:
    return DEFAULT_DATASET_ROOT


@pytest.fixture(scope="session")
def rate_book(dataset_root: Path) -> RateBook:
    return load_rate_book(dataset_root / "rates" / "rate_sheet_2026-27.xlsx")


@pytest.fixture
def today() -> date:
    return EVAL_TODAY
