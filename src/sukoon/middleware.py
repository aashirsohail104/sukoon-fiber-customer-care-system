"""LangChain agent middleware: PII, off-topic guard, dynamic prompt, limits, safe tools."""

from __future__ import annotations

import logging
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRequest,
    ModelResponse,
    PIIMiddleware,
    ToolErrorMiddleware,
    hook_config,
)
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage

from .clock import Clock, SystemClock
from .guardrails import (
    FIXED_REFUSAL,
    SAFE_TOOL_ERROR,
    customer_safe_text,
    detect_cnic,
    is_obviously_off_topic,
)
from .models import DeskContext
from .prompts import build_billing_prompt, build_customer_snapshot, current_turn_facts
from .repository import SukoonRepository

logger = logging.getLogger(__name__)


def _message_text(content: Any) -> str:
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


def last_human_text(messages: list[AnyMessage] | None) -> str | None:
    """Return the most recent human message text, if any."""

    for message in reversed(messages or []):
        if isinstance(message, HumanMessage):
            return _message_text(message.content)
    return None


class OffTopicBeforeAgentMiddleware(AgentMiddleware):
    """Agent-level defense in depth: refuse clear off-topic input with zero model calls.

    The deterministic off-topic matcher is a limited first layer, not a full
    natural-language classifier. The graph entry guard is the primary layer.
    """

    @hook_config(can_jump_to=["end"])
    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        text = last_human_text(state.get("messages"))
        if text is not None and is_obviously_off_topic(text):
            return {
                "messages": [AIMessage(content=FIXED_REFUSAL)],
                "jump_to": "end",
            }
        return None

    @hook_config(can_jump_to=["end"])
    async def abefore_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self.before_agent(state, runtime)


def build_pii_middleware() -> list[AgentMiddleware]:
    """PIIMiddleware for email (built-in) and CNIC (custom validated regex)."""

    return [
        PIIMiddleware(
            "email",
            strategy="redact",
            apply_to_input=True,
            apply_to_output=False,
            apply_to_tool_results=False,
        ),
        PIIMiddleware(
            "cnic",
            strategy="redact",
            detector=detect_cnic,
            apply_to_input=True,
            apply_to_output=False,
            apply_to_tool_results=False,
        ),
    ]


def build_model_call_limit_middleware(run_limit: int = 6) -> ModelCallLimitMiddleware:
    """Bound runaway specialist loops and end gracefully."""

    return ModelCallLimitMiddleware(run_limit=run_limit, exit_behavior="end")


def _on_tool_error(exc: Exception, request: Any) -> str:
    tool_name = "tool"
    try:
        tool_call = getattr(request, "tool_call", None) or {}
        tool_name = tool_call.get("name") or getattr(getattr(request, "tool", None), "name", "tool")
    except Exception:  # noqa: BLE001 - logging must never fail
        tool_name = "tool"
    logger.warning("tool_error tool=%s error_type=%s", tool_name, type(exc).__name__)
    return SAFE_TOOL_ERROR


def build_tool_error_middleware() -> ToolErrorMiddleware:
    """Convert unexpected tool exceptions into the fixed customer-safe message."""

    return ToolErrorMiddleware(on_error=_on_tool_error)


def sanitize_model_messages(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Keep clean conversation history + the complete current turn for a model call.

    Past turns are reduced to human messages and final assistant text so old
    tool calls/results from a different specialist can never pollute a new
    turn. Messages from the latest human message onward are preserved intact
    so an in-progress tool exchange (including post-approval results) stays
    visible to the model.
    """

    last_human_index: int | None = None
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            last_human_index = index
            break
    if last_human_index is None:
        stale: list[AnyMessage] = []
        current = list(messages)
    else:
        stale = list(messages[:last_human_index])
        current = list(messages[last_human_index:])

    clean_stale: list[AnyMessage] = []
    for message in stale:
        if isinstance(message, HumanMessage):
            clean_stale.append(message)
        elif isinstance(message, AIMessage) and not message.tool_calls:
            safe_text = customer_safe_text(_message_text(message.content))
            if safe_text:
                clean_stale.append(AIMessage(content=safe_text))
    return clean_stale[-10:] + current


class DynamicDeskPromptMiddleware(AgentMiddleware):
    """Rebuild the billing prompt from fresh DB facts before every model call.

    Also sanitizes stale history so prior tool exchanges cannot confuse a new
    turn. Intended for the precompiled billing agent (prompt must stay fresh
    across HITL resume model calls).
    """

    def __init__(
        self,
        repository: SukoonRepository,
        clock: Clock | None = None,
        timezone_name: str = "Asia/Karachi",
    ) -> None:
        super().__init__()
        self._repository = repository
        self._clock = clock or SystemClock()
        self._timezone_name = timezone_name

    def _with_dynamic_prompt(self, request: ModelRequest) -> ModelRequest:
        context = getattr(getattr(request, "runtime", None), "context", None)
        if not isinstance(context, DeskContext):
            raise ValueError("DeskContext is required for billing model calls")
        snapshot = build_customer_snapshot(
            self._repository,
            context.customer_id,
            self._clock,
            self._timezone_name,
        )
        state = request.state or {}
        turn = int(state.get("turn") or 0)
        facts = current_turn_facts(state.get("facts"), turn)
        prompt = build_billing_prompt(snapshot, facts, self._timezone_name)
        return request.override(
            system_message=SystemMessage(content=prompt),
            messages=sanitize_model_messages(list(request.messages)),
        )

    def wrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
        return handler(self._with_dynamic_prompt(request))

    async def awrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
        return await handler(self._with_dynamic_prompt(request))
