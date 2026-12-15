"""Configuration, secret handling, and dependency hygiene tests."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import SecretStr

from sukoon.config import (
    ConfigError,
    TracingStatus,
    build_chat_model,
    configure_tracing,
    get_settings,
    load_settings,
)

ROOT = Path(__file__).resolve().parents[1]
BASE_ENV = {
    "DATABASE_URL": "postgresql://demo_user:demo_pass@localhost:5432/sukoon",
    "GEMINI_API_KEY": "test-gemini-key-abc123",
    "MODEL": "gemini-test-model",
}
CONFIG_KEYS = (
    "DATABASE_URL",
    "GEMINI_API_KEY",
    "MODEL",
    "LANGSMITH_API_KEY",
    "LANGSMITH_TRACING",
    "LANGSMITH_PROJECT",
)


def _set_env(monkeypatch: pytest.MonkeyPatch, **overrides: str | None) -> None:
    for key in CONFIG_KEYS:
        monkeypatch.delenv(key, raising=False)
    values = {**BASE_ENV, **overrides}
    for key, value in values.items():
        if value is not None:
            monkeypatch.setenv(key, value)


def test_load_settings_success_from_env_dict(monkeypatch):
    _set_env(monkeypatch)
    settings = load_settings(env_file=None)
    assert settings.model == "gemini-test-model"
    assert settings.database_url.get_secret_value() == BASE_ENV["DATABASE_URL"]
    assert settings.gemini_api_key.get_secret_value() == BASE_ENV["GEMINI_API_KEY"]
    assert settings.app_timezone == "Asia/Karachi"
    assert settings.model_call_run_limit == 6


def test_missing_required_settings_list_names_only(monkeypatch):
    _set_env(
        monkeypatch,
        DATABASE_URL=None,
        GEMINI_API_KEY=None,
        MODEL=None,
    )
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env_file=None)
    message = str(exc_info.value)
    assert "DATABASE_URL" in message
    assert "GEMINI_API_KEY" in message
    assert "MODEL" in message
    for value in BASE_ENV.values():
        assert value not in message


def test_invalid_database_url_rejected_without_leaking_secret(monkeypatch):
    _set_env(
        monkeypatch,
        DATABASE_URL="http://admin:SuperSecretDbPassword@db.example/sukoon",
        GEMINI_API_KEY="SuperSecretGeminiKey999",
    )
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env_file=None)
    message = str(exc_info.value)
    assert "DATABASE_URL" in message
    assert "PostgreSQL connection URL" in message
    assert "SuperSecretDbPassword" not in message
    assert "SuperSecretGeminiKey999" not in message
    assert "admin" not in message


def test_model_required_and_whitespace_rejected(monkeypatch):
    for bad_model, expected_reason in [
        ("", "must not be empty"),
        ("   ", "must not be empty"),
        ("gemini test model", "single model identifier"),
    ]:
        _set_env(monkeypatch, MODEL=bad_model)
        with pytest.raises(ConfigError) as exc_info:
            load_settings(env_file=None)
        message = str(exc_info.value)
        assert "MODEL" in message
        assert expected_reason in message
        assert BASE_ENV["GEMINI_API_KEY"] not in message


def test_blank_gemini_key_rejected(monkeypatch):
    _set_env(monkeypatch, GEMINI_API_KEY="   ")
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env_file=None)
    message = str(exc_info.value)
    assert "GEMINI_API_KEY" in message
    assert "must not be empty" in message
    assert BASE_ENV["DATABASE_URL"] not in message


def test_build_chat_model_wiring_and_secret_repr(monkeypatch):
    raw_key = "gemini-secret-key-should-never-repr-42"
    _set_env(monkeypatch, GEMINI_API_KEY=raw_key)
    settings = load_settings(env_file=None)
    assert isinstance(settings.gemini_api_key, SecretStr)

    model = build_chat_model(settings)

    assert isinstance(model, ChatGoogleGenerativeAI)
    assert model.model == "gemini-test-model"
    assert model.vertexai is False
    assert isinstance(model.google_api_key, SecretStr)
    assert model.google_api_key.get_secret_value() == raw_key
    assert raw_key not in repr(settings)
    assert raw_key not in repr(model)
    assert raw_key not in str(settings)
    assert raw_key not in str(model)


def test_configure_tracing_disabled_by_default(monkeypatch):
    _set_env(monkeypatch)
    settings = load_settings(env_file=None)
    env: dict[str, str] = {}
    status = configure_tracing(settings, env)
    assert status == TracingStatus.DISABLED_FLAG_OFF
    assert env == {}


def test_configure_tracing_enabled_maps_into_provided_env(monkeypatch):
    _set_env(
        monkeypatch,
        LANGSMITH_TRACING="true",
        LANGSMITH_API_KEY="ls-secret-key-777",
        LANGSMITH_PROJECT="sukoon-test-project",
    )
    settings = load_settings(env_file=None)
    env: dict[str, str] = {}
    status = configure_tracing(settings, env)
    assert status == TracingStatus.ENABLED
    assert env["LANGSMITH_TRACING"] == "true"
    assert env["LANGSMITH_API_KEY"] == "ls-secret-key-777"
    assert env["LANGSMITH_PROJECT"] == "sukoon-test-project"
    assert status.value == "enabled"


def test_configure_tracing_enabled_without_key_is_disabled(monkeypatch):
    _set_env(monkeypatch, LANGSMITH_TRACING="true", LANGSMITH_API_KEY=None)
    settings = load_settings(env_file=None)
    env: dict[str, str] = {}
    status = configure_tracing(settings, env)
    assert status == TracingStatus.DISABLED_NO_KEY
    assert env == {}


def test_get_settings_is_cached(monkeypatch):
    _set_env(monkeypatch, MODEL="gemini-cached-one")
    first = get_settings()
    assert first.model == "gemini-cached-one"
    monkeypatch.setenv("MODEL", "gemini-cached-two")
    second = get_settings()
    assert second is first
    assert second.model == "gemini-cached-one"


def test_pyproject_has_no_openai_or_chainlit_dependencies():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "openai" not in text
    assert "chainlit" not in text


def test_src_has_no_openai_or_chainlit_imports():
    forbidden_roots = {"openai", "langchain_openai", "chainlit"}
    offenders: list[str] = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden_roots:
                        offenders.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module.split(".")[0] in forbidden_roots:
                    offenders.append(f"{path.name}: from {module}")
    assert offenders == []
