"""Triage classifier and specialist agent factories."""

from __future__ import annotations

from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import Runnable

from .clock import Clock, SystemClock
from .middleware import (
    DynamicDeskPromptMiddleware,
    OffTopicBeforeAgentMiddleware,
    build_model_call_limit_middleware,
    build_pii_middleware,
    build_tool_error_middleware,
)
from .models import DeskContext, DeskReply, TriageDecision
from .repository import SukoonRepository

CREDIT_APPROVAL_DESCRIPTION = (
    "Review this proposed bill credit before any money is recorded. "
    "Approve to execute the credit tool (it still re-validates ownership and the monthly-fee cap), "
    "or reject to cancel it without writing any credit row."
)


def classify_triage(
    model: BaseChatModel,
    *,
    system_prompt: str,
    customer_text: str,
) -> TriageDecision:
    """Single bounded structured-output triage call."""

    structured: Runnable[Any, Any] = model.with_structured_output(TriageDecision)
    result = structured.invoke(
        [
            SystemMessage(content=system_prompt),
            HumanMessage(content=customer_text),
        ]
    )
    if isinstance(result, TriageDecision):
        return result
    return TriageDecision.model_validate(result)


def build_fault_agent(
    *,
    model: BaseChatModel,
    tools: list[Any],
    system_prompt: str,
    run_limit: int = 6,
):
    """Fault specialist: structured DeskReply, PII/limit/tool-error/guard middleware."""

    middleware = [
        OffTopicBeforeAgentMiddleware(),
        *build_pii_middleware(),
        build_model_call_limit_middleware(run_limit),
        build_tool_error_middleware(),
    ]
    return create_agent(
        model=model,
        tools=tools,
        system_prompt=system_prompt,
        response_format=ToolStrategy(DeskReply),
        middleware=middleware,
        context_schema=DeskContext,
    )


def build_billing_agent(
    *,
    repository: SukoonRepository,
    model: BaseChatModel,
    tools: list[Any],
    clock: Clock | None = None,
    timezone_name: str = "Asia/Karachi",
    run_limit: int = 6,
):
    """Precompiled billing specialist with dynamic prompt and HITL credit approval.

    Added directly as a parent-graph node so HumanInTheLoop interrupts and
    resumes flow through the top-level checkpointer.
    """

    active_clock = clock or SystemClock()
    middleware = [
        OffTopicBeforeAgentMiddleware(),
        DynamicDeskPromptMiddleware(repository, active_clock, timezone_name),
        *build_pii_middleware(),
        build_model_call_limit_middleware(run_limit),
        build_tool_error_middleware(),
        HumanInTheLoopMiddleware(
            interrupt_on={
                "issue_credit": {
                    "allowed_decisions": ["approve", "reject"],
                    "description": CREDIT_APPROVAL_DESCRIPTION,
                }
            }
        ),
    ]
    return create_agent(
        model=model,
        tools=tools,
        system_prompt=(
            "You are the billing specialist for Sukoon Fiber Customer Care System. "
            "The full customer-aware prompt is injected before every model call."
        ),
        middleware=middleware,
        context_schema=DeskContext,
    )
