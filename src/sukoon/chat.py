"""Server-side chat streaming filter for the FastAPI + React interface.

Translates LangGraph ``astream(stream_mode=["messages", "updates"])`` events
into safe, customer-facing SSE events:

- ``phase``: coarse progress state (no internal data).
- ``token``: customer-facing assistant text chunks in order.
- ``pending_approval``: a credit proposal is paused for staff approval.
- ``error``: fixed safe message; no tracebacks or internal details.
- ``done``: turn finished, with the full emitted assistant text.

Internal triage output, tool-call arguments, ToolMessages, graph state, and
raw interrupts are never forwarded. Model text generated before a credit
interrupt is discarded rather than shown, so the customer is never told a
credit is approved/issued before the human decision and database commit.
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage

from .guardrails import SAFE_MODEL_ERROR, customer_safe_text, redact_pii
from .models import DeskContext

logger = logging.getLogger(__name__)

DISPLAY_NODES: frozenset[str] = frozenset({"fault", "billing", "status", "refuse"})
PHASE_BY_NODE: dict[str, str] = {
    "triage": "understanding",
    "check_outage": "checking_service",
    "check_tickets": "checking_service",
}

PENDING_APPROVAL_MESSAGE = (
    "Your credit request has been sent to a Sukoon Fiber staff member for approval. "
    "No credit has been issued yet: a staff member must approve it before any credit is recorded."
)

_WORD_PIECE_RE = re.compile(r"\s+|\S+")


def content_text(content: Any) -> str:
    """Extract plain text from a string or content-block list."""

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
    return ""


def reveal_chunks(text: str, target_chars: int = 28) -> list[str]:
    """Split text into small chunks whose concatenation equals ``text`` exactly."""

    if not text:
        return []
    chunks: list[str] = []
    buffer = ""
    for piece in _WORD_PIECE_RE.findall(text):
        if buffer and len(buffer) >= target_chars:
            chunks.append(buffer)
            buffer = ""
        buffer += piece
    if buffer:
        chunks.append(buffer)
    return chunks


class ChatStreamFilter:
    """Stateful filter for one graph turn's stream events."""

    def __init__(self) -> None:
        self._buffers: dict[str, list[tuple[str, str]]] = {}
        self._tool_call_nodes: set[str] = set()
        self._emitted_ids: set[str] = set()
        self._phases_seen: set[str] = set()
        self._writing_phase_sent = False
        self._pending_sent = False
        self._saw_interrupt = False
        self._interrupts: list[Any] = []
        self._final_parts: list[str] = []

    # -- public state ------------------------------------------------------

    @property
    def final_text(self) -> str:
        return "".join(self._final_parts)

    @property
    def pending_approval(self) -> bool:
        return self._saw_interrupt

    @property
    def interrupts(self) -> list[Any]:
        return list(self._interrupts)

    # -- event helpers -----------------------------------------------------

    def _phase(self, phase: str) -> list[dict[str, Any]]:
        if phase in self._phases_seen:
            return []
        self._phases_seen.add(phase)
        return [{"type": "phase", "phase": phase}]

    def _writing_phase(self) -> list[dict[str, Any]]:
        if self._writing_phase_sent:
            return []
        self._writing_phase_sent = True
        return [{"type": "phase", "phase": "writing_reply"}]

    def _drop_buffers(self, node: str | None = None) -> None:
        if node is None:
            self._buffers.clear()
            return
        self._buffers.pop(node, None)

    def _interrupt_events(self) -> list[dict[str, Any]]:
        self._saw_interrupt = True
        self._drop_buffers()
        if self._pending_sent:
            return []
        self._pending_sent = True
        return [{"type": "pending_approval", "message": PENDING_APPROVAL_MESSAGE}]

    def _emit_final_text(
        self, node: str, text: str, message_id: str | None
    ) -> list[dict[str, Any]]:
        text = customer_safe_text(text)
        if message_id:
            if message_id in self._emitted_ids:
                return []
            self._emitted_ids.add(message_id)
        buffered = self._buffers.pop(node, [])
        events: list[dict[str, Any]] = []
        events.extend(self._writing_phase())
        buffered_text = "".join(piece for _, piece in buffered)
        if len(buffered) > 1 and buffered_text == text:
            # Genuine token-by-token model streaming: preserve its chunk order.
            pieces = [piece for _, piece in buffered if piece]
        else:
            # Complete message arrived at once: reveal it in small ordered chunks.
            pieces = reveal_chunks(text)
        for piece in pieces:
            events.append({"type": "token", "text": piece})
        self._final_parts.append(text)
        return events

    # -- messages mode -----------------------------------------------------

    def process_messages(self, chunk: Any, metadata: dict[str, Any] | None) -> list[dict[str, Any]]:
        node = (metadata or {}).get("langgraph_node")
        if node not in DISPLAY_NODES:
            return []
        if not isinstance(chunk, BaseMessage):
            return []
        tool_calls = getattr(chunk, "tool_calls", None) or getattr(
            chunk, "tool_call_chunks", None
        )
        if tool_calls:
            # Never forward tool-call arguments; discard text produced by the
            # same tool-calling step (could promise an unapproved credit).
            self._tool_call_nodes.add(node)
            self._drop_buffers(node)
            return []
        if not isinstance(chunk, (AIMessage, AIMessageChunk)):
            return []
        text = content_text(chunk.content)
        if not text:
            return []
        message_id = getattr(chunk, "id", None) or "no-id"
        if message_id in self._emitted_ids:
            return []
        self._buffers.setdefault(node, []).append((message_id, text))
        return []

    # -- updates mode ------------------------------------------------------

    def process_updates(self, update: Any) -> list[dict[str, Any]]:
        if not isinstance(update, dict):
            return []
        events: list[dict[str, Any]] = []

        interrupt_payloads: list[Any] = []
        if "__interrupt__" in update:
            interrupt_payloads.append(update.get("__interrupt__"))
        for key, value in update.items():
            if key != "__interrupt__" and isinstance(value, dict) and "__interrupt__" in value:
                interrupt_payloads.append(value.get("__interrupt__"))

        if interrupt_payloads:
            values: list[Any] = []
            for payload in interrupt_payloads:
                items = payload if isinstance(payload, (list, tuple)) else [payload]
                for item in items:
                    value = getattr(item, "value", item)
                    values.append(value)
            self._interrupts = values
            is_outage_proposal = any(
                isinstance(value, dict)
                and value.get("type") == "outage_confirmation"
                for value in values
            )
            is_credit_review = any(
                isinstance(value, dict) and "action_requests" in value
                for value in values
            )
            if is_outage_proposal and not is_credit_review:
                # Engineer confirmation interrupt: the customer reply already
                # streamed; do not show a credit-approval notice or drop it.
                return events
            self._tool_call_nodes.update(DISPLAY_NODES)
            events.extend(self._interrupt_events())
            # Updates that only carry the interrupt (or a paused specialist)
            # must not emit any pre-approval text.
            return events

        for node, node_update in update.items():
            if node == "__interrupt__":
                continue
            if node in PHASE_BY_NODE:
                events.extend(self._phase(PHASE_BY_NODE[node]))
                continue
            if node not in DISPLAY_NODES:
                continue
            if not isinstance(node_update, dict):
                continue
            messages = node_update.get("messages")
            if isinstance(messages, BaseMessage):
                messages = [messages]
            if not isinstance(messages, list):
                self._drop_buffers(node)
                continue
            for message in messages:
                if not isinstance(message, AIMessage):
                    continue
                if getattr(message, "tool_calls", None):
                    continue
                text = content_text(message.content).strip()
                if not text:
                    continue
                message_id = getattr(message, "id", None)
                events.extend(self._emit_final_text(node, text, message_id))
            self._drop_buffers(node)
        return events

    # -- end of stream -----------------------------------------------------

    def finalize(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        if self._saw_interrupt:
            self._drop_buffers()
            return events
        for node, pieces in list(self._buffers.items()):
            if not pieces or node in self._tool_call_nodes:
                self._drop_buffers(node)
                continue
            text = customer_safe_text("".join(piece for _, piece in pieces))
            message_id = pieces[0][0] if pieces[0][0] != "no-id" else None
            if not text:
                self._drop_buffers(node)
                continue
            events.extend(self._emit_final_text(node, text, message_id))
            self._drop_buffers(node)
        return events


async def stream_chat_turn(
    graph: Any,
    user_text: str,
    *,
    thread_id: str,
    context: DeskContext,
    interrupt_capture: dict[str, Any] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Run one chat turn on ``graph`` and yield safe SSE event dictionaries."""

    if not isinstance(context, DeskContext):
        raise ValueError("DeskContext is required")
    masked = redact_pii(user_text.strip())
    if not masked:
        yield {"type": "error", "message": "Please type a message about your Sukoon Fiber service."}
        yield {"type": "done", "message": "", "pending_approval": False, "error": True}
        return

    stream_filter = ChatStreamFilter()
    config = {"configurable": {"thread_id": thread_id}}
    try:
        async for mode, payload in graph.astream(
            {"messages": [HumanMessage(content=masked)]},
            config=config,
            context=context,
            stream_mode=["messages", "updates"],
        ):
            if mode == "messages":
                chunk, metadata = payload
                for event in stream_filter.process_messages(chunk, metadata):
                    yield event
            elif mode == "updates":
                events = stream_filter.process_updates(payload)
                # Capture interrupts as soon as they are observed so callers can
                # register pending approvals before yielding the notice to the
                # client (the stream may be cut off right after that event).
                if interrupt_capture is not None and stream_filter.interrupts:
                    interrupt_capture["interrupts"] = stream_filter.interrupts
                for event in events:
                    yield event
        for event in stream_filter.finalize():
            yield event
        if interrupt_capture is not None:
            interrupt_capture["interrupts"] = stream_filter.interrupts
    except Exception as exc:  # noqa: BLE001 - safe streaming boundary
        logger.warning("chat_stream_failed error_type=%s", type(exc).__name__)
        if interrupt_capture is not None and stream_filter.interrupts:
            interrupt_capture["interrupts"] = stream_filter.interrupts
        yield {"type": "error", "message": SAFE_MODEL_ERROR}
        yield {
            "type": "done",
            "message": stream_filter.final_text or SAFE_MODEL_ERROR,
            "pending_approval": stream_filter.pending_approval,
            "error": True,
        }
        return

    final_text = stream_filter.final_text.strip()
    pending = stream_filter.pending_approval
    if not final_text and not pending:
        # Defensive fallback: the graph ended without customer-facing text.
        final_text = SAFE_MODEL_ERROR
        for event in stream_filter._emit_final_text("fault", final_text, None):  # noqa: SLF001
            yield event
    yield {"type": "done", "message": final_text, "pending_approval": pending}
