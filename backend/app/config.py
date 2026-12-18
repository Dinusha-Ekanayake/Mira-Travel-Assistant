"""Runtime configuration from environment variables (and the repo-root ``.env``)."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.security.tokens import derive_key

# The repository root in a checkout, and /srv/mira in the image (the Dockerfile keeps the
# same backend/ layout), so `.env`, evals/ and reports/ resolve the same way in both.
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_ROOT = REPO_ROOT / "GenAI-Intern-Take-Home-Assignment" / "ceylon-compass-dataset"

Environment = Literal["dev", "test", "demo", "prod"]
# The web server already refuses secrets shorter than 16 characters; production asks for
# what scripts/bootstrap_env.py generates (32 random bytes, 43 characters).
MIN_SECRET_CHARS = 32
MIN_PASSWORD_CHARS = 12


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MIRA_",
        env_file=REPO_ROOT / ".env",
        extra="ignore",
        # Allow Settings(field=...) in code and tests, not only the env-var aliases.
        populate_by_name=True,
    )

    env: Environment = "dev"
    dataset_root: Path = DEFAULT_DATASET_ROOT
    # Fixed booking date for reproducible quotes. Unset means "today in Sri Lanka".
    today: date | None = None

    @field_validator("today", mode="before")
    @classmethod
    def _blank_today_is_unset(cls, value: object) -> object:
        """``MIRA_TODAY=`` (as Compose passes an unset variable) means the real date."""
        return None if isinstance(value, str) and not value.strip() else value

    # Demo-only pricing overrides; refused unless env == "demo".
    pricing_overrides: Path | None = None

    # Model access. Claude is reached through an Anthropic-compatible endpoint:
    # OpenRouter by default, or Anthropic directly if ANTHROPIC_API_KEY is set instead.
    llm_base_url: str = "https://openrouter.ai/api"
    openrouter_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("OPENROUTER_API_KEY", "MIRA_OPENROUTER_API_KEY")
    )
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "MIRA_ANTHROPIC_API_KEY")
    )
    model_default: str = "anthropic/claude-sonnet-5.5"
    model_fast: str = "anthropic/claude-haiku-5.5"
    model_strong: str = "anthropic/claude-opus-5.5"
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    # Which model answers complex turns (multi-tour comparisons, long or multi-part
    # questions): "default" keeps the tested baseline; "strong" tries model_strong first
    # and falls back to model_default if that call fails.
    model_complex_route: Literal["default", "strong"] = "default"

    # Optional Jev judgment over MCP (plan section 7). Off unless enabled and given a URL;
    # startup never needs it. It only breaks ties between eligible published tours.
    jev_enabled: bool = False
    jev_url: str | None = None
    jev_tool: str = Field(default="decide", min_length=1, max_length=64)
    jev_timeout_seconds: float = Field(default=3.0, gt=0, le=30)

    @field_validator("jev_url", mode="before")
    @classmethod
    def _blank_jev_url_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    # Durable conversation state. Unset: in-process MemorySaver (tests, local dev).
    database_url: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("MIRA_DATABASE_URL")
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """``MIRA_DATABASE_URL=`` means no database, not a database at an empty address."""
        return None if isinstance(value, str) and not value.strip() else value

    # Tracing (self-hosted Langfuse). Without keys, tracing is a no-op.
    tracing_enabled: bool = Field(default=True, validation_alias=AliasChoices("MIRA_TRACING"))
    langfuse_base_url: str = Field(
        default="http://localhost:3200",
        validation_alias=AliasChoices("LANGFUSE_BASE_URL", "LANGFUSE_HOST"),
    )
    # Browsable address of the Langfuse UI, used to build trace links in reports.
    langfuse_ui_url: str = Field(
        default="http://localhost:3200", validation_alias=AliasChoices("LANGFUSE_UI_URL")
    )
    langfuse_project_id: str = "mira"
    langfuse_public_key: str | None = Field(
        default=None, validation_alias=AliasChoices("LANGFUSE_PUBLIC_KEY")
    )
    langfuse_secret_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("LANGFUSE_SECRET_KEY")
    )

    # Calls from the web server must carry this token; only then is the forwarded
    # visitor id trusted. Unset only in tests and local runs without the web tier.
    internal_token: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("MIRA_INTERNAL_TOKEN")
    )
    session_secret: SecretStr = Field(
        default=SecretStr("dev-only-insecure-session-secret-change-me"),
        validation_alias=AliasChoices("MIRA_SESSION_SECRET"),
    )
    # Seeded staff accounts (passwords from the environment, hashed at startup).
    agent_password: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("MIRA_AGENT_PASSWORD")
    )
    approver_password: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("MIRA_APPROVER_PASSWORD")
    )
    cookie_secure: bool = Field(default=False, validation_alias=AliasChoices("MIRA_COOKIE_SECURE"))
    # Small pause after a failed staff sign-in, on top of the sign-in rate limits.
    login_failure_delay_seconds: float = Field(default=0.25, ge=0, le=5)

    # Public endpoint limits (429 with Retry-After). Per verified visitor; the same limits
    # times ``rate_limit_ip_multiplier`` apply per client IP when the IP is known.
    agent_turns_per_5min: int = Field(default=20, ge=1)
    agent_turns_per_day: int = Field(default=200, ge=1)
    checkout_attempts_per_10min: int = Field(default=10, ge=1)
    consent_changes_per_10min: int = Field(default=20, ge=1)
    rate_limit_ip_multiplier: int = Field(default=3, ge=1)
    # Request size caps (413). The agent receives the whole conversation on every turn.
    max_body_bytes_agent: int = Field(default=256 * 1024, ge=1024)
    max_body_bytes_studio: int = Field(default=512 * 1024, ge=1024)
    max_body_bytes: int = Field(default=16 * 1024, ge=1024)
    agent_max_messages: int = Field(default=200, ge=1)
    agent_max_thread_id_chars: int = Field(default=128, ge=8)

    def assert_production_safe(self) -> None:
        """Refuse to start in prod with development defaults or weak secrets."""
        if self.env != "prod":
            return
        problems = []
        secret = self.session_secret.get_secret_value()
        token = self.internal_token.get_secret_value() if self.internal_token else None
        if secret.startswith("dev-only"):
            problems.append("MIRA_SESSION_SECRET is the development default; generate one")
        elif len(secret) < MIN_SECRET_CHARS:
            problems.append(f"MIRA_SESSION_SECRET must be at least {MIN_SECRET_CHARS} characters")
        if token is None:
            problems.append("MIRA_INTERNAL_TOKEN must be set")
        elif len(token) < MIN_SECRET_CHARS:
            problems.append(f"MIRA_INTERNAL_TOKEN must be at least {MIN_SECRET_CHARS} characters")
        elif token == secret:
            problems.append("MIRA_INTERNAL_TOKEN and MIRA_SESSION_SECRET must differ")
        if not self.cookie_secure:
            problems.append("MIRA_COOKIE_SECURE must be true (serve over HTTPS)")
        if self.database_url is None:
            problems.append("MIRA_DATABASE_URL must be set (in-memory state is lost on restart)")
        if self.today is not None:
            problems.append("MIRA_TODAY must be unset (a fixed date is for tests and demos)")
        for name, password in (
            ("MIRA_AGENT_PASSWORD", self.agent_password),
            ("MIRA_APPROVER_PASSWORD", self.approver_password),
        ):
            if password is None:
                problems.append(f"{name} must be set")
            elif len(password.get_secret_value()) < MIN_PASSWORD_CHARS:
                problems.append(f"{name} must be at least {MIN_PASSWORD_CHARS} characters")
        if problems:
            raise RuntimeError("unsafe production configuration: " + "; ".join(problems))

    @property
    def staff_session_key(self) -> str:
        """Signing key for staff session cookies, derived from MIRA_SESSION_SECRET."""
        return derive_key(self.session_secret.get_secret_value(), "staff-session-v1")

    @property
    def credential_tag_key(self) -> str:
        """Key for the password fingerprints that tie a session to the password in force."""
        return derive_key(self.session_secret.get_secret_value(), "staff-credential-v1")

    @property
    def workbook_path(self) -> Path:
        return self.dataset_root / "rates" / "rate_sheet_2026-27.xlsx"

    @property
    def content_root(self) -> Path:
        return self.dataset_root / "content"


@lru_cache
def get_settings() -> Settings:
    return Settings()
