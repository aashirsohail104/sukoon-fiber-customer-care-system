"""Top-level LangGraph StateGraph for Sukoon Fiber customer care."""

from __future__ import annotations

import logging
import operator
from datetime import timedelta
from typing import Annotated, Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from .agents import (
    build_bill_explainer_tool,
    build_billing_agent,
    build_fault_agent,
    classify_triage,
)
from .clock import Clock, SystemClock, format_datetime
from .guardrails import (
    FIXED_REFUSAL,
    FIXED_REFUSAL_ROMAN_URDU,
    OUTAGE_CHECK_UNAVAILABLE_FACT,
    SAFE_MODEL_ERROR,
    TICKETS_CHECK_UNAVAILABLE_FACT,
    customer_safe_text,
    extract_explicit_ticket_id,
    is_clear_status_request,
    is_obviously_off_topic,
    is_roman_urdu,
    redact_pii,
)
from .middleware import last_human_text
from .models import DeskContext, DeskReply, TicketView, TriageDecision
from .prompts import (
    build_fault_prompt,
    build_triage_prompt,
    build_customer_snapshot,
    current_turn_facts,
)
from .repository import SukoonRepository
from .tools import TICKET_NOT_FOUND_MESSAGE, build_tools

logger = logging.getLogger(__name__)

HISTORY_WINDOW = 8
OUTAGE_PROPOSAL_WINDOW_MINUTES = 30
OUTAGE_PROPOSAL_THRESHOLD = 3


class DeskState(MessagesState):
    """Top-level graph state. ``facts`` appends safely across parallel checks."""

    route: str
    turn: int
    language: str
    facts: Annotated[list[dict[str, Any]], operator.add]


def _text(content: Any) -> str:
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


def _require_context(runtime: Runtime[DeskContext]) -> DeskContext:
    context = runtime.context
    if not isinstance(context, DeskContext):
        raise ValueError("DeskContext is required for graph execution")
    return context


def _conversation_window(messages: list[AnyMessage], limit: int = HISTORY_WINDOW) -> list[AnyMessage]:
    """Masked human messages + final assistant text only, trimmed to a recent window."""

    window: list[AnyMessage] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            text = _text(message.content)
            if text.strip():
                window.append(HumanMessage(content=redact_pii(text)))
        elif isinstance(message, AIMessage) and not message.tool_calls:
            text = customer_safe_text(_text(message.content))
            if text:
                window.append(AIMessage(content=text))
    return window[-limit:]


def format_ticket_status(ticket_id: int, status: str, category: str, summary: str, latest: str) -> str:
    return (
        f"Ticket #{ticket_id} — {status} · {category}\n"
        f"Summary: {summary}\n"
        f"Latest update: {latest}"
    )


def build_graph(
    repository: SukoonRepository,
    model: BaseChatModel,
    *,
    clock: Clock | None = None,
    timezone_name: str = "Asia/Karachi",
    approver_name: str = "Demo Staff Approver",
    model_call_run_limit: int = 6,
    checkpointer: Any | None = None,
) -> CompiledStateGraph:
    """Compile the Sukoon Fiber LangGraph graph.

    Deterministic dependencies are injected so tests can use fakes without
    external credentials.
    """

    active_clock = clock or SystemClock()
    all_tools = build_tools(
        repository,
        approver_name=approver_name,
        clock=active_clock,
        timezone_name=timezone_name,
    )
    tools_by_name = {tool.name: tool for tool in all_tools}

    bill_explainer = build_bill_explainer_tool(
        model=model,
        explain_bill_tool=tools_by_name["explain_bill"],
        run_limit=min(model_call_run_limit, 4),
    )
    billing_agent = build_billing_agent(
        repository=repository,
        model=model,
        tools=[
            tools_by_name["open_ticket"],
            tools_by_name["get_ticket_status"],
            tools_by_name["issue_credit"],
            tools_by_name["explain_bill"],
            bill_explainer,
        ],
        clock=active_clock,
        timezone_name=timezone_name,
        run_limit=model_call_run_limit,
    )

    # -- deterministic ingress: PII masking + guard + clear status shortcut ---

    def ingress_node(state: DeskState) -> Command:
        """Mask the current human message in state, then guard before any LLM.

        The replacement keeps the message id so ``add_messages`` overwrites
        the raw human message in the checkpoint. No previously checkpointed
        raw PII survives in graph state, and triage/specialists only see the
        masked text.
        """

        messages = state.get("messages") or []
        last_human: HumanMessage | None = None
        for message in reversed(messages):
            if isinstance(message, HumanMessage):
                last_human = message  # type: ignore[assignment]
                break
        raw = _text(last_human.content) if last_human is not None else ""
        masked = redact_pii(raw)
        language = "roman_urdu" if is_roman_urdu(masked) else "english"
        update: dict[str, Any] = {"language": language}
        if last_human is not None and masked != raw:
            update["messages"] = [last_human.model_copy(update={"content": masked})]
        stripped = masked.strip()
        if not stripped or is_obviously_off_topic(stripped):
            update["route"] = "refuse"
            return Command(goto="refuse", update=update)
        if is_clear_status_request(stripped):
            update["route"] = "status"
            return Command(goto="status", update=update)
        return Command(goto="triage", update=update)

    # -- triage --------------------------------------------------------------

    def triage_node(
        state: DeskState,
        runtime: Runtime[DeskContext],
    ) -> Command:
        turn = int(state.get("turn") or 0) + 1
        masked = redact_pii(last_human_text(state.get("messages")) or "")
        if not masked.strip():
            return Command(goto="refuse", update={"turn": turn, "route": "refuse"})
        try:
            context = _require_context(runtime)
            snapshot = build_customer_snapshot(
                repository, context.customer_id, active_clock, timezone_name
            )
            decision = classify_triage(
                model,
                system_prompt=build_triage_prompt(snapshot, state.get("language")),
                customer_text=masked,
            )
            if not isinstance(decision, TriageDecision):
                decision = TriageDecision.model_validate(decision)
            route = decision.route
            update = {"turn": turn, "route": route}
            if route == "fault":
                # Command fan-out: both checks run in the same superstep, then fan in to fault.
                return Command(goto=["check_outage", "check_tickets"], update=update)
            return Command(goto=route, update=update)
        except Exception as exc:  # noqa: BLE001 - safe node boundary
            logger.warning("triage_failed error_type=%s", type(exc).__name__)
            return Command(
                goto=END,
                update={
                    "turn": turn,
                    "route": "error",
                    "messages": [AIMessage(content=SAFE_MODEL_ERROR)],
                },
            )

    # -- parallel checks -----------------------------------------------------

    def check_outage_node(
        state: DeskState,
        runtime: Runtime[DeskContext],
    ) -> dict[str, Any]:
        turn = int(state.get("turn") or 0)
        try:
            context = _require_context(runtime)
            customer = repository.get_customer(context.customer_id)
            if customer is None:
                raise LookupError("customer missing")
            outage = repository.find_active_outage(customer.area)
            if outage is None:
                text = f"No active outage in {customer.area}."
            else:
                eta_text = format_datetime(outage.eta, timezone_name)
                if eta_text:
                    text = (
                        f"Active outage in {customer.area}. "
                        f"Estimated restoration: {eta_text}."
                    )
                else:
                    text = f"Active outage in {customer.area}. No ETA is available yet."
        except Exception as exc:  # noqa: BLE001
            logger.warning("check_outage_failed error_type=%s", type(exc).__name__)
            text = OUTAGE_CHECK_UNAVAILABLE_FACT
        return {"facts": [{"turn": turn, "kind": "outage", "text": text}]}

    def check_tickets_node(
        state: DeskState,
        runtime: Runtime[DeskContext],
    ) -> dict[str, Any]:
        turn = int(state.get("turn") or 0)
        try:
            context = _require_context(runtime)
            tickets = repository.list_unresolved_tickets(context.customer_id)
            if not tickets:
                text = "No unresolved tickets for this customer."
            else:
                parts = []
                for ticket in tickets:
                    latest = (
                        f"{ticket.latest_event_kind}: {ticket.latest_event_note}"
                        if ticket.latest_event_note
                        else "no updates yet"
                    )
                    parts.append(
                        f"#{ticket.id} [{ticket.status}, {ticket.category}] "
                        f"{ticket.summary} (latest: {latest})"
                    )
                text = "Unresolved tickets: " + "; ".join(parts)
        except Exception as exc:  # noqa: BLE001
            logger.warning("check_tickets_failed error_type=%s", type(exc).__name__)
            text = TICKETS_CHECK_UNAVAILABLE_FACT
        return {"facts": [{"turn": turn, "kind": "tickets", "text": text}]}

    # -- fault specialist ----------------------------------------------------

    def fault_node(
        state: DeskState,
        runtime: Runtime[DeskContext],
    ) -> dict[str, Any]:
        try:
            context = _require_context(runtime)
            turn = int(state.get("turn") or 0)
            facts = current_turn_facts(state.get("facts"), turn)
            snapshot = build_customer_snapshot(
                repository, context.customer_id, active_clock, timezone_name
            )
            prompt = build_fault_prompt(
                snapshot, facts, timezone_name, language=state.get("language")
            )
            fault_agent = build_fault_agent(
                model=model,
                tools=[tools_by_name["check_outage"], tools_by_name["open_ticket"]],
                system_prompt=prompt,
                run_limit=model_call_run_limit,
            )
            history = _conversation_window(state.get("messages") or [], HISTORY_WINDOW)
            if not history:
                history = [HumanMessage(content=redact_pii(last_human_text(state.get("messages")) or ""))]
            result = fault_agent.invoke({"messages": history}, context=context)
            structured = result.get("structured_response") if isinstance(result, dict) else None
            reply: DeskReply | None = None
            if isinstance(structured, DeskReply):
                reply = structured
            elif isinstance(structured, dict):
                reply = DeskReply.model_validate(structured)
            if reply is not None and reply.message.strip():
                content = reply.message.strip()
            else:
                content = SAFE_MODEL_ERROR
            return {"messages": [AIMessage(content=content)]}
        except Exception as exc:  # noqa: BLE001
            logger.warning("fault_failed error_type=%s", type(exc).__name__)
            return {"messages": [AIMessage(content=SAFE_MODEL_ERROR)]}

    # -- automatic outage proposal (Stretch D) -------------------------------

    def outage_watch_node(
        state: DeskState,
        runtime: Runtime[DeskContext],
    ) -> dict[str, Any]:
        """Propose a new outage after 3 area tickets in 30 minutes; wait for an engineer."""

        try:
            context = _require_context(runtime)
            customer = repository.get_customer(context.customer_id)
            if customer is None:
                return {}
            area = customer.area
            if repository.find_active_outage(area) is not None:
                return {}
            since = active_clock.now() - timedelta(minutes=OUTAGE_PROPOSAL_WINDOW_MINUTES)
            recent_count = repository.count_area_tickets_since(area, since)
        except Exception as exc:  # noqa: BLE001 - never break the customer turn
            logger.warning("outage_watch_failed error_type=%s", type(exc).__name__)
            return {}
        if recent_count < OUTAGE_PROPOSAL_THRESHOLD:
            return {}

        proposed_note = (
            f"Auto-proposed outage in {area}: {recent_count} tickets opened within "
            f"{OUTAGE_PROPOSAL_WINDOW_MINUTES} minutes."
        )
        # This pauses the graph before any row is written. Resuming with
        # Command(resume={"approved": True, "engineer": "Name"}) writes the outage.
        decision = interrupt(
            {
                "type": "outage_confirmation",
                "area": area,
                "ticket_count": recent_count,
                "window_minutes": OUTAGE_PROPOSAL_WINDOW_MINUTES,
                "proposed_note": proposed_note,
            }
        )
        if not isinstance(decision, dict) or not decision.get("approved"):
            return {}
        engineer = str(decision.get("engineer") or "Network Engineer").strip()[:120]
        now = active_clock.now()
        note = f"{proposed_note} Confirmed by network engineer {engineer or 'Network Engineer'}."
        try:
            repository.create_outage(
                area,
                note,
                started_at=now,
                eta=now + timedelta(hours=3),
            )
        except Exception as exc:  # noqa: BLE001 - safe node boundary
            logger.warning("outage_create_failed error_type=%s", type(exc).__name__)
        return {}

    # -- plain Python nodes --------------------------------------------------

    def status_node(
        state: DeskState,
        runtime: Runtime[DeskContext],
    ) -> dict[str, Any]:
        roman_urdu = state.get("language") == "roman_urdu"
        try:
            context = _require_context(runtime)
            explicit_ticket_id = extract_explicit_ticket_id(
                last_human_text(state.get("messages")) or ""
            )
            tickets: list[TicketView]
            if explicit_ticket_id is not None:
                owned = repository.get_ticket_for_customer(
                    context.customer_id, explicit_ticket_id
                )
                if owned is None:
                    text = (
                        "Mujhe aap ke account par is number ka koi ticket nahi mila."
                        if roman_urdu
                        else TICKET_NOT_FOUND_MESSAGE
                    )
                    return {"messages": [AIMessage(content=text)]}
                tickets = [owned]
            else:
                tickets = repository.list_unresolved_tickets(context.customer_id)
            if not tickets:
                text = (
                    "Aap ke paas is waqt koi unresolved ticket nahi hai."
                    if roman_urdu
                    else "You have no unresolved tickets right now."
                )
            else:
                blocks = [
                    "Aap ke unresolved tickets:" if roman_urdu else "Here are your unresolved tickets:"
                ]
                for ticket in tickets:
                    if ticket.latest_event_note:
                        at_text = format_datetime(ticket.latest_event_at, timezone_name) or (
                            "waqt maloom nahi" if roman_urdu else "time unknown"
                        )
                        latest = (
                            f"{ticket.latest_event_kind or 'update'} — "
                            f"{ticket.latest_event_note} ({at_text})"
                        )
                    else:
                        latest = (
                            "Abhi tak koi update record nahi hua."
                            if roman_urdu
                            else "No updates have been recorded yet."
                        )
                    if roman_urdu:
                        blocks.append(
                            f"Ticket #{ticket.id} — {ticket.status} · {ticket.category}\n"
                            f"Khulasa: {ticket.summary}\n"
                            f"Taza update: {latest}"
                        )
                    else:
                        blocks.append(
                            format_ticket_status(
                                ticket.id,
                                ticket.status,
                                ticket.category,
                                ticket.summary,
                                latest,
                            )
                        )
                text = "\n\n".join(blocks)
            return {"messages": [AIMessage(content=text)]}
        except Exception as exc:  # noqa: BLE001
            logger.warning("status_failed error_type=%s", type(exc).__name__)
            return {"messages": [AIMessage(content=SAFE_MODEL_ERROR)]}

    def refuse_node(state: DeskState) -> dict[str, Any]:
        content = (
            FIXED_REFUSAL_ROMAN_URDU
            if state.get("language") == "roman_urdu"
            else FIXED_REFUSAL
        )
        return {"messages": [AIMessage(content=content)]}

    # -- graph wiring --------------------------------------------------------

    workflow = StateGraph(DeskState, context_schema=DeskContext)
    workflow.add_node(
        "ingress",
        ingress_node,
        destinations=("triage", "status", "refuse"),
    )
    workflow.add_node(
        "triage",
        triage_node,
        destinations=("check_outage", "check_tickets", "billing", "status", "refuse"),
    )
    workflow.add_node("check_outage", check_outage_node)
    workflow.add_node("check_tickets", check_tickets_node)
    workflow.add_node("fault", fault_node)
    workflow.add_node("outage_watch", outage_watch_node)
    workflow.add_node("status", status_node)
    workflow.add_node("refuse", refuse_node)
    # Precompiled agent added directly as a node: HITL interrupts/resumes flow
    # through the top-level checkpointer.
    workflow.add_node("billing", billing_agent)

    workflow.add_edge(START, "ingress")
    workflow.add_edge("check_outage", "fault")
    workflow.add_edge("check_tickets", "fault")
    workflow.add_edge("fault", "outage_watch")
    workflow.add_edge("outage_watch", END)
    workflow.add_edge("billing", END)
    workflow.add_edge("status", END)
    workflow.add_edge("refuse", END)

    return workflow.compile(checkpointer=checkpointer)
