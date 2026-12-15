"""Shared deterministic fixtures for the offline Sukoon Fiber test suite."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from sukoon.clock import FixedClock
from sukoon.config import get_settings
from sukoon.fakes import FakeRepository
from sukoon.graph import build_graph
from sukoon.models import DeskContext

# 12:00 noon in Asia/Karachi on the synthetic demo date.
FIXED_NOW = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(FIXED_NOW)


@pytest.fixture
def repository(clock: FixedClock) -> FakeRepository:
    return FakeRepository(clock)


@pytest.fixture
def saver() -> InMemorySaver:
    return InMemorySaver()


@pytest.fixture
def make_graph(clock: FixedClock, repository: FakeRepository, saver: InMemorySaver):
    """Build a compiled graph with deterministic dependencies injected."""

    def _build(
        model,
        *,
        repo=None,
        checkpointer=None,
        timezone_name: str = "Asia/Karachi",
        **kwargs,
    ):
        return build_graph(
            repository if repo is None else repo,
            model,
            clock=clock,
            timezone_name=timezone_name,
            checkpointer=saver if checkpointer is None else checkpointer,
            **kwargs,
        )

    return _build


@pytest.fixture
def run_turn():
    """Invoke one synchronous graph turn with trusted DeskContext."""

    def _run(
        graph,
        text: str,
        *,
        thread_id: str,
        customer_id: int,
        channel: str = "web",
    ) -> dict:
        return graph.invoke(
            {"messages": [HumanMessage(content=text)]},
            config={"configurable": {"thread_id": thread_id}},
            context=DeskContext(customer_id=customer_id, channel=channel),
        )

    return _run
