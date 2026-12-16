"""Step 14 parallel fan-out timing overlap and reducer removal error proofs."""

from __future__ import annotations

import threading
import time
from typing import Annotated, TypedDict

import pytest
from langgraph.errors import InvalidUpdateError
from langgraph.graph import END, START, StateGraph

from sukoon.fakes import FakeChatModel, FakeRepository, desk_reply_call


class _SlowRepository(FakeRepository):
    """Delegates to FakeRepository but sleeps 1s inside the two parallel checks."""

    def __init__(self, clock):
        super().__init__(clock)
        self._main_thread = threading.current_thread().ident
        self.intervals: dict[str, tuple[float, float]] = {}
        self._interval_lock = threading.Lock()

    def _worker_sleep(self, kind: str) -> None:
        if threading.current_thread().ident == self._main_thread:
            return
        with self._interval_lock:
            if kind in self.intervals:
                return
            start = time.perf_counter()
            # Mark as in-progress first so duplicate calls in the same branch
            # do not sleep twice.
            self.intervals[kind] = (start, start)
        time.sleep(1.0)
        end = time.perf_counter()
        with self._interval_lock:
            self.intervals[kind] = (start, end)

    def find_active_outage(self, area):
        self._worker_sleep("outage")
        return super().find_active_outage(area)

    def list_unresolved_tickets(self, customer_id):
        self._worker_sleep("tickets")
        return super().list_unresolved_tickets(customer_id)


def test_parallel_checks_overlap_with_one_second_sleep(make_graph, run_turn, clock):
    repository = _SlowRepository(clock)
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "fault"},
            desk_reply_call("Fault handled."),
        ]
    )
    graph = make_graph(model, repo=repository)
    started = time.perf_counter()
    result = run_turn(
        graph,
        "My internet is down.",
        thread_id="web:2:parallel-timing",
        customer_id=2,
    )
    elapsed = time.perf_counter() - started

    assert set(repository.intervals) == {"outage", "tickets"}
    outage_start, outage_end = repository.intervals["outage"]
    tickets_start, tickets_end = repository.intervals["tickets"]
    # Each waited 1 second; they must overlap and total graph time must be far
    # below sequential 2 seconds.
    overlap = min(outage_end, tickets_end) - max(outage_start, tickets_start)
    assert outage_end - outage_start >= 0.95
    assert tickets_end - tickets_start >= 0.95
    assert overlap > 0.5
    assert elapsed < 1.8
    assert len(result["facts"]) == 2
    assert {fact["kind"] for fact in result["facts"]} == {"outage", "tickets"}


class _StateWithoutReducer(TypedDict):
    facts: list[dict]


def _write_fact(kind: str):
    def node(state):
        return {"facts": [{"kind": kind}]}

    return node


def test_removing_facts_reducer_causes_langgraph_state_update_error():
    workflow = StateGraph(_StateWithoutReducer)
    workflow.add_node("outage", _write_fact("outage"))
    workflow.add_node("tickets", _write_fact("tickets"))
    workflow.add_edge(START, "outage")
    workflow.add_edge(START, "tickets")
    workflow.add_edge("outage", END)
    workflow.add_edge("tickets", END)
    graph = workflow.compile()
    with pytest.raises(InvalidUpdateError) as excinfo:
        graph.invoke({"facts": []})
    assert "facts" in str(excinfo.value)
