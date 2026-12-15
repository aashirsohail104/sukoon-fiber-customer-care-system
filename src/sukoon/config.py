"""Application configuration, secret handling, model factory, and tracing setup.

Secrets are held in ``SecretStr`` values and are never included in error
messages or logs. Environment variable values must never be printed.
"""

from __future__ import annotations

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

    @field_validator("demo_approver_name")
    @classmethod
    def _validate_approver(cls, value: str) -> str:
        raw = value.strip()
        if not raw:
            raise ValueError("must not be empty")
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
    """Minimal settings for database-only scripts (no Gemini key required)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: SecretStr

    @field_validator("database_url")
    @classmethod
    def _validate_db_url(cls, value: SecretStr) -> SecretStr:
        return Settings._validate_database_url(value)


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
) -> str:
    """Load only ``DATABASE_URL`` for schema/count scripts and report safe errors."""

    if database_url is not None:
        try:
            return Settings._validate_database_url(SecretStr(database_url)).get_secret_value()
        except ValueError as exc:
            raise ConfigError(f"Invalid configuration: DATABASE_URL: {exc}") from None
    try:
        return DatabaseSettings(_env_file=env_file).database_url.get_secret_value()  # type: ignore[call-arg]
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from None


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
