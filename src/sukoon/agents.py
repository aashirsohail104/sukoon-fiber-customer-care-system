"""Triage classifier and specialist agent factories."""

from __future__ import annotations

from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import tool
from langgraph.prebuilt.tool_node import ToolRuntime

from .clock import Clock, SystemClock
from .middleware import (
    DynamicDeskPromptMiddleware,
    MonthlyCreditAmountMiddleware,
    OffTopicBeforeAgentMiddleware,
    build_model_call_limit_middleware,
    build_pii_middleware,
    build_tool_error_middleware,
)
from .guardrails import SAFE_BUSY
from .models import DeskContext, DeskReply, TriageDecision
from .prompts import build_bill_explainer_prompt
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


def build_bill_explainer_agent(
    *,
    model: BaseChatModel,
    tools: list[Any],
    run_limit: int = 4,
):
    """Bill explainer specialist (agents-as-tools) that reads real plan/bill data only."""

    middleware = [
        *build_pii_middleware(),
        build_model_call_limit_middleware(run_limit),
        build_tool_error_middleware(),
    ]
    return create_agent(
        model=model,
        tools=tools,
        system_prompt=build_bill_explainer_prompt(),
        middleware=middleware,
        context_schema=DeskContext,
    )


def build_bill_explainer_tool(
    *,
    model: BaseChatModel,
    explain_bill_tool: Any,
    run_limit: int = 4,
):
    """Wrap the bill explainer agent as a tool callable from the billing specialist."""

    explainer = build_bill_explainer_agent(
        model=model,
        tools=[explain_bill_tool],
        run_limit=run_limit,
    )

    @tool
    def bill_explainer(question: str, runtime: ToolRuntime[DeskContext]) -> str:
        """Explain the customer's plan and bill line by line using only recorded plan and billing data."""

        try:
            context = getattr(runtime, "context", None)
            if not isinstance(context, DeskContext):
                raise ValueError("DeskContext is required")
            result = explainer.invoke(
                {"messages": [HumanMessage(content=(question or "Explain my bill.")[:500])]},
                context=DeskContext(
                    customer_id=context.customer_id,
                    channel=context.channel,
                    approver_name=context.approver_name,
                ),
            )
            messages = result.get("messages") if isinstance(result, dict) else None
            for message in reversed(messages or []):
                if isinstance(message, AIMessage) and not getattr(message, "tool_calls", None):
                    text = message.content if isinstance(message.content, str) else ""
                    if text.strip():
                        return text.strip()
            return SAFE_BUSY
        except Exception:  # noqa: BLE001 - safe tool boundary
            return SAFE_BUSY

    return bill_explainer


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
        # after_model hooks execute in reverse list order, so this runs before
        # HumanInTheLoop snapshots the action request for staff review.
        MonthlyCreditAmountMiddleware(repository),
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
