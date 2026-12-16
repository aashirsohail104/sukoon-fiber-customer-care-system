"""Fault specialist rebuilt by hand: bind_tools + ToolNode + tools_condition (Stretch E).

This is a readable comparison implementation of the agent loop that
``langchain.agents.create_agent`` builds for the fault specialist. It uses
only the low-level building blocks named in the brief:

* ``model.bind_tools(tools)`` to expose the fault tools to the model;
* ``ToolNode(tools)`` to execute requested tool calls;
* ``tools_condition`` to route from the model step to tools or to ``END``.

The compiled graph accepts the same ``DeskContext`` runtime context as the
production fault agent and returns the final assistant text.
"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import MessagesState
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.runtime import Runtime

from .guardrails import SAFE_MODEL_ERROR
from .models import DeskContext


class ManualLoopState(MessagesState):
    """Messages plus a simple model-call counter for loop protection."""

    model_calls: int


def build_manual_fault_agent(
    *,
    model: BaseChatModel,
    tools: list[Any],
    system_prompt: str,
    run_limit: int = 6,
):
    """Build the fault agent loop explicitly with bind_tools/ToolNode/tools_condition."""

    if not isinstance(run_limit, int) or run_limit < 1:
        raise ValueError("run_limit must be a positive integer")
    bound_model = model.bind_tools(tools)
    tool_node = ToolNode(tools)

    def agent_node(
        state: ManualLoopState,
        runtime: Runtime[DeskContext],
    ) -> dict[str, Any]:
        calls = int(state.get("model_calls") or 0)
        if calls >= run_limit:
            return {
                "messages": [AIMessage(content=SAFE_MODEL_ERROR)],
                "model_calls": calls,
            }
        response = bound_model.invoke(
            [SystemMessage(content=system_prompt), *state.get("messages", [])]
        )
        if not isinstance(response, AIMessage):
            response = AIMessage(content=str(getattr(response, "content", response)))
        return {"messages": [response], "model_calls": calls + 1}

    workflow = StateGraph(ManualLoopState, context_schema=DeskContext)
    workflow.add_node("agent", agent_node)
    workflow.add_node("tools", tool_node)
    workflow.add_edge(START, "agent")
    workflow.add_conditional_edges(
        "agent",
        tools_condition,
        {"tools": "tools", END: END},
    )
    workflow.add_edge("tools", "agent")
    return workflow.compile()


def manual_final_text(result: dict[str, Any]) -> str:
    """Return the last non-tool-call assistant text from a manual-loop result."""

    messages = result.get("messages") or []
    for message in reversed(messages):
        if isinstance(message, AIMessage) and not message.tool_calls:
            content = message.content
            if isinstance(content, list):
                content = "".join(
                    str(block.get("text", "")) if isinstance(block, dict) else str(block)
                    for block in content
                )
            text = str(content).strip()
            if text:
                return text
    return ""
