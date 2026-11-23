"""Clock, configuration and importer failure paths."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.clock import FixedClock, SystemClock, clock_for
from app.config import Settings
from app.pricing.overrides import OverridesError, load_overrides
from app.rates.loader import RateImportError, load_rate_book


def test_fixed_clock_returns_configured_date() -> None:
    assert clock_for(date(2026, 11, 19)).today() == date(2026, 11, 19)
    assert isinstance(clock_for(date(2026, 11, 19)), FixedClock)


def test_system_clock_used_when_no_date_configured() -> None:
    clock = clock_for(None)
    assert isinstance(clock, SystemClock)
    assert isinstance(clock.today(), date)


def test_settings_read_fixed_date_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIRA_TODAY", "2026-11-19")
    monkeypatch.setenv("MIRA_ENV", "test")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.today == date(2026, 11, 19)
    assert settings.workbook_path.name == "rate_sheet_2026-27.xlsx"


def test_missing_workbook_is_reported(tmp_path: Path) -> None:
    with pytest.raises(RateImportError, match="not found"):
        load_rate_book(tmp_path / "missing.xlsx")


def test_workbook_without_required_sheets_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.xlsx"
    workbook = Workbook()
    workbook.active.title = "Settings"  # type: ignore[union-attr]
    workbook.save(path)
    with pytest.raises(RateImportError, match="missing sheets"):
        load_rate_book(path)


def test_unreadable_override_file(tmp_path: Path) -> None:
    with pytest.raises(OverridesError, match="cannot read"):
        load_overrides(tmp_path / "absent.yaml", env="demo")


def test_malformed_yaml_override(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("day_tour_margin: [unclosed\n", encoding="utf-8")
    with pytest.raises(OverridesError, match="cannot read"):
        load_overrides(path, env="demo")


def test_blank_database_url_means_in_process_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setenv("MIRA_DATABASE_URL", "  ")
    assert Settings(_env_file=None).database_url is None  # type: ignore[call-arg]
