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
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from psycopg.types.json import Jsonb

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

    def list_for_customer(
        self, customer_id: int, limit: int = 20
    ) -> list[PendingCreditApproval]:
        own = [item for item in self._items.values() if item.customer_id == customer_id]
        own.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        return own[:limit]

    def has_pending_for_thread(self, thread_id: str) -> bool:
        return any(
            item.thread_id == thread_id and item.status == "pending"
            for item in self._items.values()
        )

    def update_decision(
        self,
        approval_id: str,
        *,
        status: str,
        decided_by: str | None,
        decided_at: str | None,
        result_message: str | None,
    ) -> None:
        item = self._items.get(approval_id)
        if item is None:
            return
        item.status = status
        item.decided_by = decided_by
        item.decided_at = decided_at
        item.result_message = result_message

    def clear(self) -> None:
        self._items.clear()


# ---------------------------------------------------------------------------
# PostgreSQL-backed stores (shared across serverless API instances)
# ---------------------------------------------------------------------------

ConnectionFactory = Callable[[], AbstractContextManager[Any]]

# Arbitrary-but-stable transaction advisory lock key for schema creation.
_WEB_STATE_SCHEMA_LOCK_ID = 0x53554B4F4F4F  # "SUKOO"

WEB_STATE_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS app_sessions (
        token            text        PRIMARY KEY,
        customer_id      integer     NOT NULL,
        customer_name    text        NOT NULL,
        area             text        NOT NULL,
        plan             text        NOT NULL,
        session_id       text        NOT NULL,
        thread_id        text        NOT NULL,
        pending_approval boolean     NOT NULL DEFAULT false,
        created_at       timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS app_sessions_thread_idx ON app_sessions (thread_id)",
    """
    CREATE TABLE IF NOT EXISTS staff_sessions (
        token      text        PRIMARY KEY,
        name       text        NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS credit_approvals (
        id             text        PRIMARY KEY,
        thread_id      text        NOT NULL,
        customer_id    integer     NOT NULL,
        customer_name  text        NOT NULL,
        tool_name      text        NOT NULL,
        args           jsonb       NOT NULL DEFAULT '{}'::jsonb,
        description    text        NOT NULL DEFAULT '',
        created_at     timestamptz NOT NULL DEFAULT now(),
        status         text        NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'approved', 'rejected', 'error')),
        decided_by     text,
        decided_at     timestamptz,
        result_message text
    )
    """,
    "CREATE INDEX IF NOT EXISTS credit_approvals_thread_idx ON credit_approvals (thread_id, status)",
    "CREATE INDEX IF NOT EXISTS credit_approvals_status_idx ON credit_approvals (status, created_at)",
)

_APPROVAL_COLUMNS = (
    "id, thread_id, customer_id, customer_name, tool_name, args, description, "
    "created_at, status, decided_by, decided_at, result_message"
)


def ensure_web_state_schema(connection_factory: ConnectionFactory) -> None:
    """Create the shared web-session and approval tables if they are missing."""

    with connection_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (_WEB_STATE_SCHEMA_LOCK_ID,))
            for statement in WEB_STATE_SCHEMA_STATEMENTS:
                cur.execute(statement)
        conn.commit()


def _isoformat(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _row_to_approval(row: dict[str, Any]) -> PendingCreditApproval:
    args = row.get("args")
    if isinstance(args, str):
        # jsonb normally decodes automatically; tolerate a raw JSON string.
        import json

        args = json.loads(args)
    return PendingCreditApproval(
        id=row["id"],
        thread_id=row["thread_id"],
        customer_id=row["customer_id"],
        customer_name=row["customer_name"],
        tool_name=row["tool_name"],
        args=dict(args or {}),
        description=row["description"] or "",
        created_at=_isoformat(row["created_at"]) or "",
        status=row["status"],
        decided_by=row["decided_by"],
        decided_at=_isoformat(row["decided_at"]),
        result_message=row["result_message"],
    )


class DbStaffSessionStore:
    """PostgreSQL-backed staff sessions (separate cookie namespace)."""

    def __init__(self, connection_factory: ConnectionFactory) -> None:
        self._connection_factory = connection_factory

    def login(self, name: str) -> StaffUser:
        token = secrets.token_urlsafe(32)
        user = StaffUser(name=name, token=token)
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staff_sessions (token, name) VALUES (%s, %s)",
                    (token, name),
                )
            conn.commit()
        return user

    def get(self, token: str | None) -> StaffUser | None:
        if not token:
            return None
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT token, name FROM staff_sessions WHERE token = %s",
                    (token,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return StaffUser(name=row["name"], token=row["token"])

    def delete(self, token: str | None) -> None:
        if not token:
            return
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM staff_sessions WHERE token = %s", (token,))
            conn.commit()

    def clear(self) -> None:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM staff_sessions")
            conn.commit()


class DbApprovalStore:
    """PostgreSQL-backed registry of interrupted credit requests for staff review.

    Serverless API instances do not share process memory. Pending approvals are
    stored in PostgreSQL so a proposal registered while handling a customer chat
    is visible to the staff console on any other instance.
    """

    def __init__(self, connection_factory: ConnectionFactory) -> None:
        self._connection_factory = connection_factory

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
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                # Serialize registration per thread across API instances.
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (thread_id,))
                cur.execute(
                    f"SELECT {_APPROVAL_COLUMNS} FROM credit_approvals "
                    "WHERE thread_id = %s AND status = 'pending' ORDER BY created_at, id",
                    (thread_id,),
                )
                existing = [_row_to_approval(row) for row in cur.fetchall()]
                if existing:
                    return existing
                created_at = datetime.now(timezone.utc)
                created: list[PendingCreditApproval] = []
                for action in actions:
                    approval_id = uuid.uuid4().hex
                    args = dict(action["args"])
                    cur.execute(
                        "INSERT INTO credit_approvals "
                        "(id, thread_id, customer_id, customer_name, tool_name, args, "
                        "description, created_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            approval_id,
                            thread_id,
                            customer_id,
                            customer_name,
                            action["tool_name"],
                            Jsonb(args),
                            action["description"],
                            created_at,
                        ),
                    )
                    created.append(
                        PendingCreditApproval(
                            id=approval_id,
                            thread_id=thread_id,
                            customer_id=customer_id,
                            customer_name=customer_name,
                            tool_name=action["tool_name"],
                            args=args,
                            description=action["description"],
                            created_at=created_at.isoformat(),
                        )
                    )
            conn.commit()
        return created

    def get(self, approval_id: str) -> PendingCreditApproval | None:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_APPROVAL_COLUMNS} FROM credit_approvals WHERE id = %s",
                    (approval_id,),
                )
                row = cur.fetchone()
        return _row_to_approval(row) if row else None

    def list_pending(self) -> list[PendingCreditApproval]:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_APPROVAL_COLUMNS} FROM credit_approvals "
                    "WHERE status = 'pending' ORDER BY created_at, id"
                )
                rows = cur.fetchall()
        return [_row_to_approval(row) for row in rows]

    def list_recent(self, limit: int = 10) -> list[PendingCreditApproval]:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_APPROVAL_COLUMNS} FROM credit_approvals "
                    "WHERE status <> 'pending' "
                    "ORDER BY COALESCE(decided_at, created_at) DESC, id DESC LIMIT %s",
                    (limit,),
                )
                rows = cur.fetchall()
        return [_row_to_approval(row) for row in rows]

    def list_for_customer(
        self, customer_id: int, limit: int = 20
    ) -> list[PendingCreditApproval]:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_APPROVAL_COLUMNS} FROM credit_approvals "
                    "WHERE customer_id = %s "
                    "ORDER BY created_at DESC, id DESC LIMIT %s",
                    (customer_id, limit),
                )
                rows = cur.fetchall()
        return [_row_to_approval(row) for row in rows]

    def has_pending_for_thread(self, thread_id: str) -> bool:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM credit_approvals "
                    "WHERE thread_id = %s AND status = 'pending' LIMIT 1",
                    (thread_id,),
                )
                return cur.fetchone() is not None

    def update_decision(
        self,
        approval_id: str,
        *,
        status: str,
        decided_by: str | None,
        decided_at: str | None,
        result_message: str | None,
    ) -> None:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE credit_approvals "
                    "SET status = %s, decided_by = %s, decided_at = %s, result_message = %s "
                    "WHERE id = %s",
                    (status, decided_by, decided_at, result_message, approval_id),
                )
            conn.commit()

    def clear(self) -> None:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM credit_approvals")
            conn.commit()
