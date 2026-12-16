"""Application configuration, secret handling, model factory, and tracing setup.

Secrets are held in ``SecretStr`` values and are never included in error
messages or logs. Environment variable values must never be printed.
"""

from __future__ import annotations

import os
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any, MutableMapping

from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid.

    The message lists variable names and reasons only — never values.
    """


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and optional ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Required
    database_url: SecretStr
    gemini_api_key: SecretStr
    model: str

    # Optional observability
    langsmith_api_key: SecretStr | None = None
    langsmith_tracing: bool = False
    langsmith_project: str = "sukoon-fiber-customer-care-system"

    # Optional separate staff approval console authentication (Stretch A)
    staff_access_code: SecretStr | None = None
    staff_approver_name: str = "Demo Staff Approver"

    # Optional demo / runtime tuning
    demo_approver_name: str = "Demo Staff Approver"
    app_timezone: str = "Asia/Karachi"
    gemini_timeout_seconds: float = 30.0
    gemini_max_retries: int = 2
    model_call_run_limit: int = 6

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not raw:
            raise ValueError("must not be empty")
        if not (raw.startswith("postgresql://") or raw.startswith("postgres://")):
            raise ValueError("must be a PostgreSQL connection URL")
        return SecretStr(raw)

    @field_validator("staff_access_code", mode="before")
    @classmethod
    def _blank_staff_code_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("staff_access_code")
    @classmethod
    def _validate_staff_code(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw:
            return None
        return SecretStr(raw)

    @field_validator("staff_approver_name", "demo_approver_name")
    @classmethod
    def _validate_staff_name(cls, value: str) -> str:
        raw = value.strip()
        if not raw:
            raise ValueError("must not be empty")
        return raw

    @field_validator("gemini_api_key")
    @classmethod
    def _validate_gemini_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not raw:
            raise ValueError("must not be empty")
        return SecretStr(raw)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, value: str) -> str:
        raw = value.strip()
        if not raw:
            raise ValueError("must not be empty")
        if any(ch.isspace() for ch in raw):
            raise ValueError("must be a single model identifier")
        return raw

    @field_validator("langsmith_project")
    @classmethod
    def _validate_project(cls, value: str) -> str:
        raw = value.strip()
        if not raw:
            raise ValueError("must not be empty")
        return raw

    @field_validator("gemini_timeout_seconds")
    @classmethod
    def _validate_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("must be greater than zero")
        return value

    @field_validator("gemini_max_retries")
    @classmethod
    def _validate_retries(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be zero or greater")
        return value

    @field_validator("model_call_run_limit")
    @classmethod
    def _validate_run_limit(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    @field_validator("app_timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        raw = value.strip()
        try:
            ZoneInfo(raw)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("must be a valid IANA timezone name") from None
        return raw


class DatabaseSettings(BaseSettings):
    """Database connection settings with explicit Neon branch separation.

    ``DATABASE_URL`` is the active working database (local fallback or dev).
    ``NEON_DEV_DATABASE_URL`` points at the Neon ``dev`` branch and
    ``NEON_PRODUCTION_DATABASE_URL`` points at the Neon ``production`` branch.
    The app itself only ever reads ``DATABASE_URL``; scripts select a profile
    explicitly so production is never accidentally used for class/dev work.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: SecretStr | None = None
    neon_dev_database_url: SecretStr | None = None
    neon_production_database_url: SecretStr | None = None

    @field_validator(
        "database_url",
        "neon_dev_database_url",
        "neon_production_database_url",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "database_url", "neon_dev_database_url", "neon_production_database_url"
    )
    @classmethod
    def _validate_db_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        return Settings._validate_database_url(value)


DATABASE_PROFILES = ("default", "dev", "production")


def active_database_profile(default: str = "default") -> str:
    """Return the configured database profile name (never a secret)."""

    raw = (os.environ.get("DATABASE_PROFILE") or default or "default").strip().lower()
    if raw not in DATABASE_PROFILES:
        raise ConfigError(
            "Invalid configuration: DATABASE_PROFILE: must be default, dev, or production"
        )
    return raw


class GeminiSettings(BaseSettings):
    """Minimal settings for model-only scripts and model factory wiring."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    gemini_api_key: SecretStr
    model: str
    gemini_timeout_seconds: float = 30.0
    gemini_max_retries: int = 2

    @field_validator("gemini_api_key")
    @classmethod
    def _validate_key(cls, value: SecretStr) -> SecretStr:
        return Settings._validate_gemini_key(value)

    @field_validator("model")
    @classmethod
    def _validate_model_name(cls, value: str) -> str:
        return Settings._validate_model(value)

    @field_validator("gemini_timeout_seconds")
    @classmethod
    def _validate_timeout(cls, value: float) -> float:
        return Settings._validate_timeout(value)

    @field_validator("gemini_max_retries")
    @classmethod
    def _validate_retries(cls, value: int) -> int:
        return Settings._validate_retries(value)


def load_gemini_settings(*, env_file: str | Path | None = ".env") -> GeminiSettings:
    try:
        return GeminiSettings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from None


def load_database_url(
    database_url: str | None = None,
    *,
    env_file: str | Path | None = ".env",
    profile: str | None = None,
) -> str:
    """Load a PostgreSQL URL for the selected profile and report safe errors.

    * ``default`` (app): requires ``DATABASE_URL``.
    * ``dev``: uses ``NEON_DEV_DATABASE_URL`` when set, otherwise
      ``DATABASE_URL`` (so class work never falls through to production).
    * ``production``: requires ``NEON_PRODUCTION_DATABASE_URL`` and never
      falls back to any dev/local URL.

    No secret value is ever included in an error message.
    """

    if database_url is not None:
        try:
            return Settings._validate_database_url(SecretStr(database_url)).get_secret_value()
        except ValueError as exc:
            raise ConfigError(f"Invalid configuration: DATABASE_URL: {exc}") from None
    try:
        settings = DatabaseSettings(_env_file=env_file)  # type: ignore[call-arg]
        selected = (profile or active_database_profile()).strip().lower()
    except ConfigError:
        raise
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from None
    if selected not in DATABASE_PROFILES:
        raise ConfigError(
            "Invalid configuration: DATABASE_PROFILE: must be default, dev, or production"
        )

    def _value(secret: SecretStr | None) -> str | None:
        if secret is None:
            return None
        raw = secret.get_secret_value().strip()
        return raw or None

    default_url = _value(settings.database_url)
    dev_url = _value(settings.neon_dev_database_url)
    prod_url = _value(settings.neon_production_database_url)

    if selected == "production":
        chosen, variable = prod_url, "NEON_PRODUCTION_DATABASE_URL"
    elif selected == "dev":
        if dev_url is not None:
            chosen, variable = dev_url, "NEON_DEV_DATABASE_URL"
        else:
            chosen, variable = default_url, "DATABASE_URL"
    else:
        chosen, variable = default_url, "DATABASE_URL"

    if not chosen:
        raise ConfigError(
            f"Missing required setting: {variable}. "
            f"Add {variable} to .env (copy .env.example) and try again."
        )
    return chosen


def _format_validation_error(exc: ValidationError) -> str:
    """Format validation errors using variable names and reasons only."""

    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part).upper() for part in error.get("loc", ())) or "CONFIG"
        reason = str(error.get("msg", "invalid value"))
        parts.append(f"{location}: {reason}")
    return "Invalid configuration: " + "; ".join(parts)


def load_settings(*, env_file: str | Path | None = ".env") -> Settings:
    """Load and validate settings.

    ``env_file=None`` disables ``.env`` loading (used by tests).
    Raises :class:`ConfigError` with a secret-free message on invalid input.
    """

    try:
        return Settings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process."""

    return load_settings()


def build_chat_model(settings: Settings | GeminiSettings) -> ChatGoogleGenerativeAI:
    """Single place where the Gemini chat model is constructed.

    Uses the Gemini Developer API (not Vertex AI). ``MODEL`` comes only from
    validated settings.
    """

    return ChatGoogleGenerativeAI(
        model=settings.model,
        google_api_key=settings.gemini_api_key,
        temperature=0.2,
        timeout=settings.gemini_timeout_seconds,
        max_retries=settings.gemini_max_retries,
        vertexai=False,
    )


class TracingStatus(str, Enum):
    ENABLED = "enabled"
    DISABLED_FLAG_OFF = "disabled_flag_off"
    DISABLED_NO_KEY = "disabled_no_key"


def configure_tracing(
    settings: Settings,
    environ: MutableMapping[str, str] | None = None,
) -> TracingStatus:
    """Enable LangSmith tracing only with both flag on and a non-empty key.

    Returns a status safe to log. Never returns or logs the key.
    """

    import os

    env: MutableMapping[str, str] = os.environ if environ is None else environ
    if not settings.langsmith_tracing:
        return TracingStatus.DISABLED_FLAG_OFF
    key: Any = settings.langsmith_api_key
    key_value = key.get_secret_value().strip() if key is not None else ""
    if not key_value:
        return TracingStatus.DISABLED_NO_KEY
    env["LANGSMITH_TRACING"] = "true"
    env["LANGSMITH_API_KEY"] = key_value
    env["LANGSMITH_PROJECT"] = settings.langsmith_project
    return TracingStatus.ENABLED
