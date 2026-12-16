"""ToolRuntime tools. Customer identity comes from trusted runtime context only.

Model-visible tool schemas contain business arguments only. ``customer_id``
and ``approved_by`` are never model-visible arguments.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from langchain_core.tools import BaseTool, tool
from langgraph.prebuilt.tool_node import ToolRuntime

from .clock import Clock, SystemClock, format_datetime
from .guardrails import SAFE_BUSY
from .models import TICKET_CATEGORIES, DeskContext, DeskReply
from .repository import MAX_SUMMARY_LENGTH, SukoonRepository

logger = logging.getLogger(__name__)

CATEGORY_LABELS = {
    "no_internet": "no internet",
    "slow_speed": "slow speed",
    "billing": "billing",
    "other": "other issue",
}
TICKET_NOT_FOUND_MESSAGE = "I couldn't find a ticket with that number on your account."


# ---------------------------------------------------------------------------
# Pure implementation helpers (testable without ToolRuntime)
# ---------------------------------------------------------------------------


def check_outage_impl(
    repository: SukoonRepository,
    customer_id: int,
    area: str,
    clock: Clock | None = None,
    timezone_name: str = "Asia/Karachi",
) -> str:
    """Read-only outage lookup scoped to the authenticated customer's area."""

    customer = repository.get_customer(customer_id)
    if customer is None:
        return "I couldn't verify your account right now. Please try again in a minute."
    registered = customer.area
    outage = repository.find_active_outage(registered)
    requested = area.strip() if isinstance(area, str) else ""
    prefix = ""
    if requested and requested.casefold() != registered.casefold():
        prefix = f"I checked your registered area, {registered}. "
    if outage is None:
        return prefix + f"There is no active outage in {registered} right now."
    eta_text = format_datetime(outage.eta, timezone_name)
    if eta_text:
        return (
            prefix
            + f"There is an active outage in {registered}. Estimated restoration: {eta_text}."
        )
    return prefix + f"There is an active outage in {registered}. No ETA is available yet."


def get_ticket_status_impl(
    repository: SukoonRepository,
    customer_id: int,
    ticket_id: int,
    timezone_name: str = "Asia/Karachi",
) -> str:
    """Return owned ticket details, or the same polite not-found reply otherwise."""

    if isinstance(ticket_id, bool) or not isinstance(ticket_id, int) or ticket_id <= 0:
        return "Please provide a valid positive ticket number."
    ticket = repository.get_ticket_for_customer(customer_id, ticket_id)
    if ticket is None:
        return TICKET_NOT_FOUND_MESSAGE
    if ticket.latest_event_note:
        at_text = format_datetime(ticket.latest_event_at, timezone_name) or "time unknown"
        latest = f"{ticket.latest_event_kind or 'update'} — {ticket.latest_event_note} ({at_text})"
    else:
        latest = "No updates have been recorded yet."
    return (
        f"Ticket #{ticket.id} — {ticket.status} · {ticket.category}\n"
        f"Summary: {ticket.summary}\n"
        f"Latest update: {latest}"
    )


def _rejected_reply(message: str) -> dict[str, Any]:
    return DeskReply(
        message=message,
        ticket_id=None,
        is_new=False,
        outage_eta=None,
    ).model_dump()


def open_ticket_impl(
    repository: SukoonRepository,
    customer_id: int,
    category: str,
    summary: str,
    clock: Clock | None = None,
    timezone_name: str = "Asia/Karachi",
) -> dict[str, Any]:
    """Create or reuse the customer's unresolved ticket for a category."""

    if not isinstance(category, str) or category not in TICKET_CATEGORIES:
        return _rejected_reply(
            "I can only open tickets for no internet, slow speed, billing, or other issues. "
            "No ticket was created."
        )
    if not isinstance(summary, str) or not summary.strip():
        return _rejected_reply(
            "Please share a short description of the issue. No ticket was created."
        )
    cleaned_summary = summary.strip()
    if len(cleaned_summary) > MAX_SUMMARY_LENGTH:
        return _rejected_reply(
            "That description is too long for a ticket summary. Please shorten it. "
            "No ticket was created."
        )

    result = repository.open_or_reuse_ticket(customer_id, category, cleaned_summary)
    eta_text = format_datetime(result.outage_eta, timezone_name)
    label = CATEGORY_LABELS[category]

    if result.is_new:
        message = f"I've opened ticket #{result.ticket_id} for {label}."
    else:
        message = (
            f"You already have an open ticket for {label}: ticket #{result.ticket_id}. "
            "I'm using that existing ticket, so no new ticket was created."
        )

    if result.outage_id is not None:
        if eta_text:
            message += (
                f" It is linked to the active outage in {result.customer_area}."
                f" Estimated restoration: {eta_text}."
            )
        else:
            message += (
                f" It is linked to outage #{result.outage_id} in {result.customer_area};"
                " no restoration ETA is available yet."
            )

    return DeskReply(
        message=message,
        ticket_id=result.ticket_id,
        is_new=result.is_new,
        outage_eta=eta_text,
    ).model_dump()


def issue_credit_impl(
    repository: SukoonRepository,
    customer_id: int,
    ticket_id: int,
    amount: int,
    approved_by: str,
) -> str:
    """Execute an already human-approved credit; re-validate ownership and cap."""

    if isinstance(ticket_id, bool) or not isinstance(ticket_id, int) or ticket_id <= 0:
        return "That ticket number isn't valid, so no credit was issued."
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        return "A credit amount must be a positive whole number of rupees. No credit was issued."

    result = repository.issue_credit(customer_id, ticket_id, amount, approved_by)
    if result.ok:
        return (
            f"Credit of PKR {result.amount:,} has been issued on ticket #{result.ticket_id} "
            f"and recorded. Approved by {result.approved_by}."
        )
    reason = result.reason or ""
    if reason == "exceeds_monthly_fee":
        return (
            f"That credit of PKR {amount:,} exceeds the monthly fee cap for this account, "
            "so it cannot be approved. No credit was issued."
        )
    if reason == "not_found_or_unauthorized":
        return "That ticket could not be found on your account, so no credit was issued."
    if reason == "invalid_amount":
        return "A credit amount must be a positive whole number of rupees. No credit was issued."
    if reason == "approval_required":
        return "A credit cannot be issued without a named staff approver. No credit was issued."
    return "The credit request could not be approved. No credit was issued."


def explain_bill_impl(
    repository: SukoonRepository,
    customer_id: int,
    timezone_name: str = "Asia/Karachi",
) -> str:
    """Explain the bill strictly from the customer's plan and recorded credits.

    No taxes, add-ons, or line items exist in the schema, so none are invented.
    """
    try:
        customer = repository.get_customer(customer_id)
        if customer is None:
            return SAFE_BUSY
        credits = repository.list_credits_for_customer(customer_id)
    except Exception:  # noqa: BLE001 - safe tool boundary
        return SAFE_BUSY
    lines = [
        f"Plan: {customer.plan}",
        f"Monthly fee: PKR {customer.monthly_fee:,}",
    ]
    total_credits = 0
    if credits:
        for credit in credits:
            total_credits += int(credit.amount)
            at_text = format_datetime(credit.created_at, timezone_name) or "time unknown"
            lines.append(
                f"Credit #{credit.id} on ticket #{credit.ticket_id}: "
                f"PKR {credit.amount:,} (approved by {credit.approved_by}, {at_text})"
            )
    else:
        lines.append("Credits on record: none")
    lines.append(f"Net bill after credits: PKR {customer.monthly_fee - total_credits:,}")
    lines.append(
        "No other charges, taxes, or add-ons are recorded in the billing system."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tool factory
# ---------------------------------------------------------------------------


def _context_from_runtime(runtime: ToolRuntime[DeskContext]) -> DeskContext:
    context = getattr(runtime, "context", None)
    if not isinstance(context, DeskContext):
        raise ValueError("DeskContext is required")
    return context


def _customer_id_from_runtime(runtime: ToolRuntime[DeskContext]) -> int:
    return _context_from_runtime(runtime).customer_id


def build_tools(
    repository: SukoonRepository,
    approver_name: str,
    clock: Clock | None = None,
    timezone_name: str = "Asia/Karachi",
) -> list[BaseTool]:
    """Build the four tools bound to a repository, clock, and server approver."""

    active_clock = clock or SystemClock()

    def _guard(tool_name: str, action: Any) -> Any:
        try:
            return action()
        except Exception as exc:  # noqa: BLE001 - safe tool boundary
            logger.warning("tool_failed tool=%s error_type=%s", tool_name, type(exc).__name__)
            return SAFE_BUSY

    @tool
    def check_outage(area: str, runtime: ToolRuntime[DeskContext]) -> str:
        """Check the active outage for the customer's registered service area."""

        def action() -> str:
            return check_outage_impl(
                repository,
                _customer_id_from_runtime(runtime),
                area,
                active_clock,
                timezone_name,
            )

        return _guard("check_outage", action)

    @tool
    def get_ticket_status(ticket_id: int, runtime: ToolRuntime[DeskContext]) -> str:
        """Get status, category, summary, and latest update for a ticket owned by the customer."""

        def action() -> str:
            return get_ticket_status_impl(
                repository,
                _customer_id_from_runtime(runtime),
                ticket_id,
                timezone_name,
            )

        return _guard("get_ticket_status", action)

    @tool
    def open_ticket(
        category: Literal["no_internet", "slow_speed", "billing", "other"],
        summary: str,
        runtime: ToolRuntime[DeskContext],
    ) -> dict[str, Any]:
        """Open a ticket for the customer, or reuse their existing unresolved ticket for the category."""

        def action() -> dict[str, Any]:
            return open_ticket_impl(
                repository,
                _customer_id_from_runtime(runtime),
                category,
                summary,
                active_clock,
                timezone_name,
            )

        return _guard("open_ticket", action)

    @tool
    def issue_credit(ticket_id: int, amount: int, runtime: ToolRuntime[DeskContext]) -> str:
        """Propose a bill credit on a ticket (PKR amount). Requires human staff approval before execution."""

        def action() -> str:
            context = _context_from_runtime(runtime)
            # Trusted authenticated staff identity (from server session) wins
            # over the configured demo approver fallback. Never model-supplied.
            effective_approver = (context.approver_name or approver_name).strip()
            return issue_credit_impl(
                repository,
                context.customer_id,
                ticket_id,
                amount,
                effective_approver,
            )

        return _guard("issue_credit", action)

    @tool
    def explain_bill(runtime: ToolRuntime[DeskContext]) -> str:
        """Read the customer's actual plan, monthly fee, and recorded credits; invents no line items."""

        def action() -> str:
            return explain_bill_impl(
                repository,
                _customer_id_from_runtime(runtime),
                timezone_name,
            )

        return _guard("explain_bill", action)

    return [check_outage, get_ticket_status, open_ticket, issue_credit, explain_bill]
