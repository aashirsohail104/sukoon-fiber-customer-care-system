"""Opt-in integration tests that skip cleanly when external credentials are absent.

These tests only read credential *presence* without printing values. They make
no network calls while credentials are absent and report the required BLOCKED
skip marker.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from sukoon.chat import content_text
from sukoon.clock import FixedClock
from sukoon.db import connect
from sukoon.fakes import FakeChatModel, FakeRepository
from sukoon.guardrails import FIXED_REFUSAL
from sukoon.graph import build_graph
from sukoon.models import DeskContext
from sukoon.repository import SukoonRepository

pytestmark = pytest.mark.external

ROOT = Path(__file__).resolve().parents[1]
EXTERNAL_KEYS = ("DATABASE_URL", "GEMINI_API_KEY", "MODEL")
FIXED_NOW = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)


def _dotenv_present_keys() -> set[str]:
    """Return names of configured keys in .env without exposing values."""

    env_path = ROOT / ".env"
    present: set[str] = set()
    if not env_path.is_file():
        return present
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if name.startswith("export "):
            name = name[len("export ") :].strip()
        name = name.upper()
        if name not in EXTERNAL_KEYS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].strip()
        if value:
            present.add(name)
    return present


def _present_external_keys() -> set[str]:
    present = _dotenv_present_keys()
    for key in EXTERNAL_KEYS:
        if (os.environ.get(key) or "").strip():
            present.add(key)
    return present


def _require_credentials(*keys: str) -> None:
    present = _present_external_keys()
    for key in keys:
        if key not in present:
            pytest.skip(f"BLOCKED BY EXTERNAL CREDENTIAL: {key} is not configured")


def _database_url() -> str:
    from sukoon.config import load_database_url

    return load_database_url()


@pytest.mark.database
def test_real_database_counts_and_partial_unique_index():
    _require_credentials("DATABASE_URL")
    url = _database_url()
    repository = SukoonRepository.from_url(url)
    counts = repository.count_rows()
    assert counts == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }

    with connect(url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() AND tablename = %s AND indexname = %s",
                ("tickets", "one_open_ticket_per_category"),
            )
            row = cursor.fetchone()
    assert row is not None
    indexdef = " ".join(str(row["indexdef"]).split())
    assert "UNIQUE INDEX one_open_ticket_per_category" in indexdef
    assert "customer_id" in indexdef
    assert "category" in indexdef
    assert "status <> 'resolved'" in indexdef


@pytest.mark.database
def test_real_checkpointer_persists_state_across_reopen_without_touching_app_tables():
    _require_credentials("DATABASE_URL")
    from sukoon.checkpointer import open_sync_checkpointer

    url = _database_url()
    clock = FixedClock(FIXED_NOW)
    repository = FakeRepository(clock)
    unique_thread = f"external-checkpointer:{uuid.uuid4().hex}"
    config = {"configurable": {"thread_id": unique_thread}}
    context = DeskContext(customer_id=2, channel="web")

    with open_sync_checkpointer(url) as saver:
        graph = build_graph(
            repository,
            FakeChatModel(script=[]),
            clock=clock,
            checkpointer=saver,
        )
        result = graph.invoke(
            {"messages": [HumanMessage(content="Tell me a joke")]},
            config=config,
            context=context,
        )
        assert result["messages"][-1].content == FIXED_REFUSAL
        assert result["route"] == "refuse"

    with open_sync_checkpointer(url) as reopened_saver:
        reopened_graph = build_graph(
            repository,
            FakeChatModel(script=[]),
            clock=clock,
            checkpointer=reopened_saver,
        )
        state = reopened_graph.get_state(config)
    assert state.values.get("route") == "refuse"
    contents = [str(message.content) for message in state.values.get("messages", [])]
    assert "Tell me a joke" in contents
    assert FIXED_REFUSAL in contents
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }


def test_real_gemini_reply_is_non_empty():
    _require_credentials("GEMINI_API_KEY", "MODEL")
    from sukoon.config import build_chat_model, load_gemini_settings

    settings = load_gemini_settings()
    model = build_chat_model(settings)
    response = model.invoke("Reply with the single word OK.")
    text = content_text(response.content)
    assert text.strip() != ""
