"""Production refuses development defaults, weak secrets and test-only settings."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from app.api.routes_studio import ApproveIn, RejectIn
from app.config import Settings


def _prod(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "env": "prod",
        "session_secret": SecretStr("S" * 43),
        "internal_token": SecretStr("T" * 43),
        "cookie_secure": True,
        "database_url": SecretStr("postgresql://mira@db/mira"),
        "agent_password": SecretStr("agent-password-1"),
        "approver_password": SecretStr("approver-password-1"),
        "today": None,
    }
    return Settings(**{**base, **overrides})


def test_a_complete_production_configuration_is_accepted() -> None:
    _prod().assert_production_safe()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"session_secret": SecretStr("dev-only-insecure-session-secret-change-me")},
         "MIRA_SESSION_SECRET is the development default"),
        ({"session_secret": SecretStr("short-secret-1234")}, "SESSION_SECRET must be at least"),
        ({"internal_token": None}, "MIRA_INTERNAL_TOKEN must be set"),
        ({"internal_token": SecretStr("short-token-12345")}, "INTERNAL_TOKEN must be at least"),
        ({"internal_token": SecretStr("S" * 43)}, "must differ"),
        ({"cookie_secure": False}, "MIRA_COOKIE_SECURE"),
        ({"database_url": None}, "MIRA_DATABASE_URL must be set"),
        ({"today": date(2026, 11, 19)}, "MIRA_TODAY must be unset"),
        ({"agent_password": None}, "MIRA_AGENT_PASSWORD must be set"),
        ({"approver_password": SecretStr("short")}, "MIRA_APPROVER_PASSWORD must be at least"),
    ],
)  # fmt: skip
def test_unsafe_production_settings_are_refused(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(RuntimeError, match=message):
        _prod(**overrides).assert_production_safe()


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(RuntimeError) as caught:
        _prod(
            database_url=None, today=date(2026, 11, 19), cookie_secure=False
        ).assert_production_safe()
    text = str(caught.value)
    assert "MIRA_DATABASE_URL" in text
    assert "MIRA_TODAY" in text
    assert "MIRA_COOKIE_SECURE" in text


def test_development_is_not_checked() -> None:
    Settings(_env_file=None, env="dev").assert_production_safe()  # type: ignore[call-arg]


def test_blank_mira_today_means_the_real_date(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIRA_TODAY", "")  # what Compose passes for ${MIRA_TODAY:-}
    assert Settings(_env_file=None).today is None  # type: ignore[call-arg]


def test_staff_session_key_is_derived_not_the_raw_secret() -> None:
    settings = _prod()
    secret = settings.session_secret.get_secret_value()
    assert settings.staff_session_key != secret
    assert settings.credential_tag_key not in (secret, settings.staff_session_key)
    assert _prod(session_secret=SecretStr("Z" * 43)).staff_session_key != settings.staff_session_key


def test_blank_studio_review_notes_are_refused() -> None:
    with pytest.raises(ValidationError):
        RejectIn(note="   ")
    assert RejectIn(note="  needs a source  ").note == "needs a source"
    assert ApproveIn(note=None).note is None
