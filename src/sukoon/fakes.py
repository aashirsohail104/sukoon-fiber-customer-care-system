"""Deterministic in-memory test doubles for offline tests and demos.

Nothing in production paths (``fastapi_app``, ``demo``) imports this module.
The fake repository mirrors the repository contract and invariants so the
real LangGraph, middleware, and HITL code can be exercised without external
credentials. It is NOT evidence of live Neon or live Gemini behavior.
"""

from __future__ import annotations

import copy
import json
import re
import threading
from collections.abc import AsyncIterator, Iterator, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    BaseMessageChunk,
    HumanMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field, PrivateAttr

from .clock import Clock, format_datetime
from .guardrails import FIXED_REFUSAL
from .models import (
    TICKET_CATEGORIES,
    CreditResult,
    Customer,
    DeskReply,
    Outage,
    TicketEvent,
    TicketOpenResult,
    TicketStatus,
    TicketView,
)
from .repository import (
    MAX_SUMMARY_LENGTH,
    RepositoryError,
    RepositoryValidationError,
)

# 12:00 noon in Karachi on the synthetic demo date (inside 09:00–21:00).
DEFAULT_FAKE_NOW = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)
DEFAULT_TIMEZONE = "Asia/Karachi"


# ---------------------------------------------------------------------------
# FakeChatModel
# ---------------------------------------------------------------------------


def ai_text(text: str) -> AIMessage:
    return AIMessage(content=text)


def ai_tool_call(name: str, args: dict[str, Any], call_id: str | None = None) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": name,
                "args": args,
                "id": call_id or f"call_{name}_{abs(hash((name, json.dumps(args, sort_keys=True)))) % 100000}",
                "type": "tool_call",
            }
        ],
    )


def desk_reply_call(
    message: str,
    *,
    ticket_id: int | None = None,
    is_new: bool = False,
    outage_eta: str | None = None,
    call_id: str | None = None,
) -> AIMessage:
    """An AIMessage calling the ToolStrategy structured-output tool ``DeskReply``."""

    return ai_tool_call(
        "DeskReply",
        {
            "message": message,
            "ticket_id": ticket_id,
            "is_new": is_new,
            "outage_eta": outage_eta,
        },
        call_id=call_id or "call_desk_reply",
    )


def triage_route(route: str, reason: str = "test") -> dict[str, Any]:
    return {"route": route, "reason": reason}


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return "" if content is None else str(content)


class _StructuredRunnable(Runnable[Any, Any]):
    """Minimal structured-output wrapper backed by a ``FakeChatModel`` script."""

    def __init__(self, model: "FakeChatModel", schema: Any) -> None:
        self._model = model
        self._schema = schema

    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        messages = self._model._coerce_messages(input)
        self._model._record_call(messages)
        item = self._model._pop_script_item()
        if isinstance(item, Exception):
            raise item
        if isinstance(item, self._schema):
            return item
        if isinstance(item, dict):
            return self._schema.model_validate(item)
        if isinstance(item, AIMessage):
            item = _content_to_text(item.content)
        if isinstance(item, str):
            try:
                return self._schema.model_validate_json(item)
            except Exception:
                return self._schema.model_validate(json.loads(item))
        raise TypeError(f"Unsupported scripted structured output: {type(item).__name__}")

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        return self.invoke(input, config, **kwargs)


class FakeChatModel(BaseChatModel):
    """Scripted chat model recording every message list it receives.

    ``script`` items may be ``AIMessage`` objects, plain strings (assistant
    text), dicts (structured-output data for ``with_structured_output``), or
    exceptions to raise on that call. When the script is exhausted the model
    returns ``default_reply`` (or repeats the last item when ``repeat_last``).
    """

    script: list[Any] = Field(default_factory=list)
    calls: list[list[BaseMessage]] = Field(default_factory=list)
    tools_seen: list[list[str]] = Field(default_factory=list)
    default_reply: str = "I can help with that."
    repeat_last: bool = False
    stream_word_chunks: bool = True
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    @property
    def _llm_type(self) -> str:
        return "fake-chat-model"

    # -- script helpers ----------------------------------------------------

    def _pop_script_item(self) -> Any:
        with self._lock:
            if not self.script:
                return self.default_reply
            if self.repeat_last and len(self.script) == 1:
                return self.script[0]
            return self.script.pop(0)

    def _record_call(self, messages: Sequence[BaseMessage]) -> None:
        copies = [message.model_copy(deep=True) for message in messages]
        with self._lock:
            self.calls.append(copies)

    @staticmethod
    def _coerce_messages(input: Any) -> list[BaseMessage]:
        if isinstance(input, str):
            return [HumanMessage(content=input)]
        if isinstance(input, BaseMessage):
            return [input]
        if isinstance(input, dict) and "messages" in input:
            return list(input["messages"])
        if isinstance(input, Sequence):
            return list(input)
        raise TypeError(f"Unsupported model input: {type(input).__name__}")

    # -- BaseChatModel interface ------------------------------------------

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Runnable[Any, Any]:
        names = [str(getattr(tool, "name", tool)) for tool in tools]
        with self._lock:
            self.tools_seen.append(names)
        return self.bind(tools=names, **kwargs)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Runnable[Any, Any]:
        return _StructuredRunnable(self, schema)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self._record_call(messages)
        item = self._pop_script_item()
        if isinstance(item, Exception):
            raise item
        if isinstance(item, str):
            message: BaseMessage = AIMessage(content=item)
        elif isinstance(item, AIMessage):
            message = item
        else:
            raise TypeError(f"Unsupported scripted model output: {type(item).__name__}")
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        result = self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        message = result.generations[0].message
        if isinstance(message, AIMessage) and message.tool_calls:
            tool_call_chunks = [
                {
                    "name": tc["name"],
                    "args": json.dumps(tc.get("args", {}), sort_keys=True),
                    "id": tc.get("id") or f"call_{index}",
                    "index": index,
                    "type": "tool_call_chunk",
                }
                for index, tc in enumerate(message.tool_calls)
            ]
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=message.content,
                    id=message.id,
                    tool_call_chunks=tool_call_chunks,
                )
            )
            return
        text = _content_to_text(message.content)
        if not self.stream_word_chunks or not text:
            yield ChatGenerationChunk(
                message=AIMessageChunk(content=text, id=message.id)
            )
            return
        pieces = re.findall(r"\S+\s*", text) or [text]
        for piece in pieces:
            yield ChatGenerationChunk(
                message=AIMessageChunk(content=piece, id=message.id)
            )

    # -- assertions helpers ------------------------------------------------

    def captured_texts(self) -> list[list[str]]:
        """Return a readable text dump of each recorded call for assertions."""

        dumps: list[list[str]] = []
        for messages in self.calls:
            dumps.append([_content_to_text(message.content) for message in messages])
        return dumps

    def all_captured_strings(self) -> list[str]:
        strings: list[str] = []
        for messages in self.calls:
            for message in messages:
                strings.append(_content_to_text(message.content))
                for tool_call in getattr(message, "tool_calls", None) or []:
                    strings.append(json.dumps(tool_call.get("args", {}), sort_keys=True))
        return strings


# ---------------------------------------------------------------------------
# FakeRepository
# ---------------------------------------------------------------------------


class FakeRepository:
    """In-memory repository mirroring the SQL repository contracts.

    Holds synthetic data only. All mutations are serialized with a lock so
    concurrent tool calls observe the same one-unresolved-ticket invariant as
    the PostgreSQL partial unique index.
    """

    def __init__(
        self,
        clock: Clock | None = None,
        *,
        timezone_name: str = DEFAULT_TIMEZONE,
    ) -> None:
        from .clock import FixedClock

        self.clock = clock or FixedClock(DEFAULT_FAKE_NOW)
        self.timezone_name = timezone_name
        self.fail_on: set[str] = set()
        self._lock = threading.RLock()
        now = self.clock.now()
        self._customers: dict[int, Customer] = {
            c.id: c
            for c in [
                Customer(id=1, name="Ahmed Raza", phone="0300-0000101", cnic="42101-0000001-1", email="ahmed@example.com", area="Gulshan-e-Iqbal", plan="Fiber 20 Mbps", monthly_fee=3500),
                Customer(id=2, name="Ayesha Siddiqui", phone="0300-0000102", cnic="42101-0000002-2", email="ayesha@example.com", area="Gulshan-e-Iqbal", plan="Fiber 50 Mbps", monthly_fee=5500),
                Customer(id=3, name="Danish Hussain", phone="0300-0000103", cnic="42101-0000003-3", email="danish@example.com", area="Gulshan-e-Iqbal", plan="Fiber 20 Mbps", monthly_fee=3500),
                Customer(id=4, name="Fatima Malik", phone="0300-0000104", cnic="35202-0000004-4", email="fatima@example.com", area="Johar Town", plan="Fiber 50 Mbps", monthly_fee=5500),
                Customer(id=5, name="Usman Tariq", phone="0300-0000105", cnic="35202-0000005-5", email="usman@example.com", area="Johar Town", plan="Fiber 100 Mbps", monthly_fee=8500),
                Customer(id=6, name="Sana Iqbal", phone="0300-0000106", cnic="35202-0000006-6", email="sana@example.com", area="Johar Town", plan="Fiber 20 Mbps", monthly_fee=3500),
                Customer(id=7, name="Hamza Qureshi", phone="0300-0000107", cnic="61101-0000007-7", email="hamza@example.com", area="G-11", plan="Fiber 50 Mbps", monthly_fee=5500),
                Customer(id=8, name="Zainab Abbasi", phone="0300-0000108", cnic="61101-0000008-8", email="zainab@example.com", area="G-11", plan="Fiber 50 Mbps", monthly_fee=5500),
            ]
        }
        self._outages: dict[int, Outage] = {
            1: Outage(
                id=1,
                area="Gulshan-e-Iqbal",
                started_at=now - timedelta(hours=2),
                eta=now + timedelta(hours=3),
                status="active",
                note="Fibre cut on the main road. Repair crew on site.",
            ),
            2: Outage(
                id=2,
                area="G-11",
                started_at=now - timedelta(days=3),
                eta=now - timedelta(days=2),
                status="resolved",
                note="Power failure at the exchange.",
            ),
        }
        self._tickets: dict[int, dict[str, Any]] = {
            1001: self._ticket(1001, 1, "no_internet", "open", "normal", "No internet since this morning.", 1, now - timedelta(minutes=90), now - timedelta(minutes=90)),
            1002: self._ticket(1002, 4, "slow_speed", "in_progress", "normal", "Speed drops to 2 Mbps every evening.", None, now - timedelta(days=2), now - timedelta(days=1)),
            1003: self._ticket(1003, 7, "billing", "open", "normal", "Charged twice this month.", None, now - timedelta(days=1), now - timedelta(days=1)),
            1004: self._ticket(1004, 8, "no_internet", "resolved", "normal", "Down during the exchange power failure.", 2, now - timedelta(days=3), now - timedelta(days=2)),
        }
        self._events: dict[int, TicketEvent] = {
            1: TicketEvent(id=1, ticket_id=1001, at=now - timedelta(minutes=90), kind="opened", note="Opened by chat."),
            2: TicketEvent(id=2, ticket_id=1001, at=now - timedelta(minutes=90), kind="linked_outage", note="Linked to outage 1."),
            3: TicketEvent(id=3, ticket_id=1002, at=now - timedelta(days=2), kind="opened", note="Opened by chat."),
            4: TicketEvent(id=4, ticket_id=1003, at=now - timedelta(days=1), kind="opened", note="Opened by chat."),
            5: TicketEvent(id=5, ticket_id=1004, at=now - timedelta(days=3), kind="opened", note="Opened by chat."),
            6: TicketEvent(id=6, ticket_id=1004, at=now - timedelta(days=2), kind="resolved", note="Exchange power restored."),
        }
        self._credits: dict[int, dict[str, Any]] = {}
        self._next_ticket_id = 1005
        self._next_event_id = 7
        self._next_credit_id = 1
        self.open_ticket_calls = 0

    @staticmethod
    def _ticket(
        ticket_id: int,
        customer_id: int,
        category: str,
        status: str,
        priority: str,
        summary: str,
        outage_id: int | None,
        created_at: datetime,
        updated_at: datetime,
    ) -> dict[str, Any]:
        return {
            "id": ticket_id,
            "customer_id": customer_id,
            "category": category,
            "status": status,
            "priority": priority,
            "summary": summary,
            "outage_id": outage_id,
            "created_at": created_at,
            "updated_at": updated_at,
        }

    def _maybe_fail(self, operation: str) -> None:
        if operation in self.fail_on:
            raise RepositoryError(f"injected failure: {operation}")

    # -- reads -------------------------------------------------------------

    def find_customer_by_phone(self, phone: str) -> Customer | None:
        self._maybe_fail("find_customer_by_phone")
        if not isinstance(phone, str):
            raise RepositoryValidationError("phone: must be text")
        with self._lock:
            for customer in self._customers.values():
                if customer.phone == phone.strip():
                    return customer.model_copy(deep=True)
        return None

    def get_customer(self, customer_id: int) -> Customer | None:
        self._maybe_fail("get_customer")
        with self._lock:
            customer = self._customers.get(customer_id)
            return customer.model_copy(deep=True) if customer else None

    def find_active_outage(self, area: str) -> Outage | None:
        self._maybe_fail("find_active_outage")
        if not isinstance(area, str) or not area.strip():
            raise RepositoryValidationError("area: invalid length")
        with self._lock:
            matches = [
                outage
                for outage in self._outages.values()
                if outage.area == area.strip() and outage.status == "active"
            ]
            if not matches:
                return None
            matches.sort(key=lambda o: (o.started_at, o.id), reverse=True)
            return matches[0].model_copy(deep=True)

    def _latest_event(self, ticket_id: int) -> TicketEvent | None:
        events = [event for event in self._events.values() if event.ticket_id == ticket_id]
        if not events:
            return None
        events.sort(key=lambda e: (e.at, e.id), reverse=True)
        return events[0]

    def _ticket_view(self, ticket: dict[str, Any]) -> TicketView:
        latest = self._latest_event(int(ticket["id"]))
        return TicketView(
            **ticket,
            latest_event_kind=latest.kind if latest else None,
            latest_event_note=latest.note if latest else None,
            latest_event_at=latest.at if latest else None,
        )

    def list_unresolved_tickets(self, customer_id: int) -> list[TicketView]:
        self._maybe_fail("list_unresolved_tickets")
        with self._lock:
            rows = [
                ticket
                for ticket in self._tickets.values()
                if ticket["customer_id"] == customer_id and ticket["status"] != "resolved"
            ]
            rows.sort(key=lambda t: (t["updated_at"], t["id"]), reverse=True)
            return [self._ticket_view(row.model_copy() if hasattr(row, "model_copy") else copy.deepcopy(row)) for row in rows]

    def get_ticket_for_customer(self, customer_id: int, ticket_id: int) -> TicketView | None:
        self._maybe_fail("get_ticket_for_customer")
        with self._lock:
            ticket = self._tickets.get(ticket_id)
            if ticket is None or ticket["customer_id"] != customer_id:
                return None
            return self._ticket_view(copy.deepcopy(ticket))

    # -- writes ------------------------------------------------------------

    def open_or_reuse_ticket(
        self, customer_id: int, category: str, summary: str
    ) -> TicketOpenResult:
        self._maybe_fail("open_or_reuse_ticket")
        if not isinstance(category, str) or category not in TICKET_CATEGORIES:
            raise RepositoryValidationError("category: unsupported value")
        if not isinstance(summary, str):
            raise RepositoryValidationError("summary: must be text")
        cleaned = summary.strip()
        if not cleaned or len(cleaned) > MAX_SUMMARY_LENGTH:
            raise RepositoryValidationError("summary: must be 1-500 characters")
        with self._lock:
            self.open_ticket_calls += 1
            customer = self._customers.get(customer_id)
            if customer is None:
                raise RepositoryValidationError("customer: not found")
            active_outage = None
            for outage in self._outages.values():
                if outage.area == customer.area and outage.status == "active":
                    if active_outage is None or (outage.started_at, outage.id) > (
                        active_outage.started_at,
                        active_outage.id,
                    ):
                        active_outage = outage
            now = self.clock.now()
            existing = None
            for ticket in self._tickets.values():
                if (
                    ticket["customer_id"] == customer_id
                    and ticket["category"] == category
                    and ticket["status"] != "resolved"
                ):
                    existing = ticket
                    break
            if existing is not None:
                outage_eta = None
                if existing["outage_id"] is not None and active_outage is not None:
                    if existing["outage_id"] == active_outage.id:
                        outage_eta = active_outage.eta
                elif existing["outage_id"] is not None:
                    linked = self._outages.get(existing["outage_id"])
                    outage_eta = linked.eta if linked else None
                return TicketOpenResult(
                    ticket_id=int(existing["id"]),
                    is_new=False,
                    category=category,
                    status=existing["status"],
                    summary=existing["summary"],
                    outage_id=existing["outage_id"],
                    outage_eta=outage_eta,
                    customer_area=customer.area,
                    monthly_fee=customer.monthly_fee,
                )

            ticket_id = self._next_ticket_id
            self._next_ticket_id += 1
            outage_id = active_outage.id if active_outage else None
            priority = "high" if category == "no_internet" and outage_id is not None else "normal"
            self._tickets[ticket_id] = self._ticket(
                ticket_id,
                customer_id,
                category,
                "open",
                priority,
                cleaned,
                outage_id,
                now,
                now,
            )
            event_id = self._next_event_id
            self._next_event_id += 1
            note = "Opened by chat."
            if outage_id is not None:
                note += f" Linked to outage {outage_id}."
            self._events[event_id] = TicketEvent(
                id=event_id, ticket_id=ticket_id, at=now, kind="opened", note=note
            )
            return TicketOpenResult(
                ticket_id=ticket_id,
                is_new=True,
                category=category,
                status="open",
                summary=cleaned,
                outage_id=outage_id,
                outage_eta=active_outage.eta if (active_outage and outage_id is not None) else None,
                customer_area=customer.area,
                monthly_fee=customer.monthly_fee,
            )

    def issue_credit(
        self, customer_id: int, ticket_id: int, amount: int, approved_by: str
    ) -> CreditResult:
        self._maybe_fail("issue_credit")
        if not isinstance(approved_by, str) or not approved_by.strip():
            return CreditResult(ok=False, ticket_id=ticket_id, amount=amount, reason="approval_required")
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise RepositoryValidationError("amount: must be an integer")
        if amount <= 0:
            return CreditResult(ok=False, ticket_id=ticket_id, amount=amount, reason="invalid_amount")
        with self._lock:
            ticket = self._tickets.get(ticket_id)
            if ticket is None or ticket["customer_id"] != customer_id:
                return CreditResult(
                    ok=False,
                    ticket_id=ticket_id,
                    amount=amount,
                    reason="not_found_or_unauthorized",
                )
            customer = self._customers[customer_id]
            if amount > customer.monthly_fee:
                return CreditResult(
                    ok=False,
                    ticket_id=ticket_id,
                    amount=amount,
                    reason="exceeds_monthly_fee",
                )
            credit_id = self._next_credit_id
            self._next_credit_id += 1
            self._credits[credit_id] = {
                "id": credit_id,
                "ticket_id": ticket_id,
                "customer_id": customer_id,
                "amount": amount,
                "approved_by": approved_by.strip(),
                "created_at": self.clock.now(),
            }
            return CreditResult(
                ok=True,
                ticket_id=ticket_id,
                amount=amount,
                credit_id=credit_id,
                approved_by=approved_by.strip(),
            )

    def list_credits_for_customer(self, customer_id: int) -> list[Any]:
        self._maybe_fail("list_credits_for_customer")
        from .models import CreditRecord

        with self._lock:
            rows = [
                row
                for row in self._credits.values()
                if int(row["customer_id"]) == customer_id
            ]
            rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
            return [CreditRecord.model_validate(row) for row in rows]

    def count_area_tickets_since(self, area: str, since: datetime) -> int:
        self._maybe_fail("count_area_tickets_since")
        if not isinstance(area, str) or not area.strip():
            raise RepositoryValidationError("area: invalid length")
        with self._lock:
            customer_ids = {
                customer.id
                for customer in self._customers.values()
                if customer.area == area.strip()
            }
            return sum(
                1
                for ticket in self._tickets.values()
                if ticket["customer_id"] in customer_ids and ticket["created_at"] >= since
            )

    def create_outage(
        self,
        area: str,
        note: str,
        *,
        started_at: datetime,
        eta: datetime | None = None,
    ) -> Outage:
        self._maybe_fail("create_outage")
        if not isinstance(area, str) or not area.strip():
            raise RepositoryValidationError("area: invalid length")
        if not isinstance(note, str) or not note.strip():
            raise RepositoryValidationError("note: must be 1-500 characters")
        with self._lock:
            outage_id = max(self._outages) + 1 if self._outages else 1
            outage = Outage(
                id=outage_id,
                area=area.strip(),
                started_at=started_at,
                eta=eta,
                status="active",
                note=note.strip(),
            )
            self._outages[outage_id] = outage
            return outage.model_copy(deep=True)

    def count_rows(self) -> dict[str, int]:
        self._maybe_fail("count_rows")
        with self._lock:
            return {
                "customers": len(self._customers),
                "outages": len(self._outages),
                "tickets": len(self._tickets),
                "ticket_events": len(self._events),
                "credits": len(self._credits),
            }

    # -- test inspection helpers ------------------------------------------

    def credit_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [copy.deepcopy(row) for row in self._credits.values()]

    def ticket_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [copy.deepcopy(row) for row in self._tickets.values()]

    def event_rows(self) -> list[TicketEvent]:
        with self._lock:
            return [event.model_copy(deep=True) for event in self._events.values()]
