"""Runtime configuration from environment variables (and the repo-root ``.env``)."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_ROOT = REPO_ROOT / "GenAI-Intern-Take-Home-Assignment" / "ceylon-compass-dataset"

Environment = Literal["dev", "test", "demo", "prod"]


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

    def assert_production_safe(self) -> None:
        """Refuse to start in prod with development defaults."""
        if self.env != "prod":
            return
        problems = []
        if self.session_secret.get_secret_value().startswith("dev-only"):
            problems.append("MIRA_SESSION_SECRET")
        if self.internal_token is None:
            problems.append("MIRA_INTERNAL_TOKEN")
        if not self.cookie_secure:
            problems.append("MIRA_COOKIE_SECURE")
        if problems:
            raise RuntimeError(f"unsafe production configuration: set {problems}")

    @property
    def workbook_path(self) -> Path:
        return self.dataset_root / "rates" / "rate_sheet_2026-27.xlsx"

    @property
    def content_root(self) -> Path:
        return self.dataset_root / "content"


@lru_cache
def get_settings() -> Settings:
    return Settings()
