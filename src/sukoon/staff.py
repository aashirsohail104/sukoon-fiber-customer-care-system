"""Separate staff authentication, pending credit approvals, and resumable HITL records.

Staff authentication is deliberately independent from customer phone lookup:
a staff member logs in with ``STAFF_ACCESS_CODE`` and receives a separate
HttpOnly cookie. The authenticated staff display name comes from server
configuration, never from the model or the customer, and is passed to the
resumed graph through trusted ``DeskContext.approver_name``.
"""

from __future__ import annotations

import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

STAFF_AUTH_REQUIRED_MESSAGE = "Staff sign-in is required to review credit requests."
STAFF_NOT_CONFIGURED_MESSAGE = "The staff approval console is not configured."
STAFF_INVALID_CODE_MESSAGE = "That staff access code is not valid."
STAFF_ALREADY_DECIDED_MESSAGE = "This approval request is no longer pending."


@dataclass(frozen=True)
class StaffUser:
    name: str
    token: str

    def public(self) -> dict[str, Any]:
        return {"name": self.name}


class StaffSessionStore:
    """Process-local opaque staff sessions (separate cookie namespace)."""

    def __init__(self) -> None:
        self._sessions: dict[str, StaffUser] = {}

    def login(self, name: str) -> StaffUser:
        token = secrets.token_urlsafe(32)
        user = StaffUser(name=name, token=token)
        self._sessions[token] = user
        return user

    def get(self, token: str | None) -> StaffUser | None:
        if not token:
            return None
        return self._sessions.get(token)

    def delete(self, token: str | None) -> None:
        if token:
            self._sessions.pop(token, None)

    def clear(self) -> None:
        self._sessions.clear()


def verify_staff_code(provided: str, expected: str) -> bool:
    """Constant-time comparison of the configured staff access code."""

    if not isinstance(provided, str) or not isinstance(expected, str):
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def pending_actions_from_interrupts(values: Any) -> list[dict[str, Any]]:
    """Extract human-review tool requests from captured LangGraph interrupt values."""

    if values is None:
        return []
    items = values if isinstance(values, (list, tuple)) else [values]
    actions: list[dict[str, Any]] = []
    for item in items:
        value = getattr(item, "value", item)
        if not isinstance(value, dict):
            continue
        requests = value.get("action_requests") or []
        configs = value.get("review_configs") or []
        for index, request in enumerate(requests):
            if not isinstance(request, dict):
                continue
            config = (
                configs[index]
                if index < len(configs) and isinstance(configs[index], dict)
                else {}
            )
            actions.append(
                {
                    "tool_name": str(request.get("name", "tool")),
                    "args": dict(request.get("args") or {}),
                    "description": str(
                        request.get("description") or config.get("description") or ""
                    ),
                }
            )
    return actions


@dataclass
class PendingCreditApproval:
    id: str
    thread_id: str
    customer_id: int
    customer_name: str
    tool_name: str
    args: dict[str, Any]
    description: str
    created_at: str
    status: str = "pending"  # pending | approved | rejected | error
    decided_by: str | None = None
    decided_at: str | None = None
    result_message: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "customer_name": self.customer_name,
            "tool_name": self.tool_name,
            "ticket_id": self.args.get("ticket_id"),
            "amount": self.args.get("amount"),
            "description": self.description,
            "created_at": self.created_at,
            "status": self.status,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at,
            "result_message": self.result_message,
        }


class ApprovalStore:
    """Server-side registry of interrupted credit requests for staff review."""

    def __init__(self) -> None:
        self._items: dict[str, PendingCreditApproval] = {}
        self._lock: Any = None

    def register_from_interrupts(
        self,
        *,
        thread_id: str,
        customer_id: int,
        customer_name: str,
        interrupts: Any,
    ) -> list[PendingCreditApproval]:
        actions = pending_actions_from_interrupts(interrupts)
        if not actions:
            return []
        # Idempotent per paused thread: never duplicate the same proposal.
        existing = [
            item
            for item in self._items.values()
            if item.thread_id == thread_id and item.status == "pending"
        ]
        if existing:
            return existing
        created_at = datetime.now(timezone.utc).isoformat()
        created: list[PendingCreditApproval] = []
        for action in actions:
            approval_id = uuid.uuid4().hex
            record = PendingCreditApproval(
                id=approval_id,
                thread_id=thread_id,
                customer_id=customer_id,
                customer_name=customer_name,
                tool_name=action["tool_name"],
                args=action["args"],
                description=action["description"],
                created_at=created_at,
            )
            self._items[approval_id] = record
            created.append(record)
        return created

    def get(self, approval_id: str) -> PendingCreditApproval | None:
        return self._items.get(approval_id)

    def list_pending(self) -> list[PendingCreditApproval]:
        pending = [item for item in self._items.values() if item.status == "pending"]
        pending.sort(key=lambda item: item.created_at)
        return pending

    def list_recent(self, limit: int = 10) -> list[PendingCreditApproval]:
        decided = [item for item in self._items.values() if item.status != "pending"]
        decided.sort(key=lambda item: item.decided_at or item.created_at, reverse=True)
        return decided[:limit]

    def clear(self) -> None:
        self._items.clear()
