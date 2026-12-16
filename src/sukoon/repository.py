"""Repository layer: every SQL statement lives here, parameterized with psycopg.

Nothing in this module builds SQL with string formatting. Ownership is always
enforced in SQL predicates, and writes run inside explicit transactions.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Any

from . import db
from .models import (
    TICKET_CATEGORIES,
    CreditRecord,
    CreditResult,
    Customer,
    Outage,
    TicketOpenResult,
    TicketView,
)

logger = logging.getLogger(__name__)

MAX_SUMMARY_LENGTH = 500
MAX_AREA_LENGTH = 80
MAX_PHONE_LENGTH = 32
MAX_APPROVER_LENGTH = 120

ConnectionFactory = Callable[[], AbstractContextManager[Any]]


class RepositoryError(RuntimeError):
    """Sanitized database failure; the original exception is never surfaced."""


class RepositoryValidationError(ValueError):
    """Raised when repository input fails validation before SQL executes."""


# ---------------------------------------------------------------------------
# Static SQL statements (never interpolated)
# ---------------------------------------------------------------------------

SQL_FIND_CUSTOMER_BY_PHONE = """
SELECT id, name, phone, cnic, email, area, plan, monthly_fee
FROM customers
WHERE phone = %s
"""

SQL_GET_CUSTOMER = """
SELECT id, name, phone, cnic, email, area, plan, monthly_fee
FROM customers
WHERE id = %s
"""

SQL_FIND_ACTIVE_OUTAGE = """
SELECT id, area, started_at, eta, status, note
FROM outages
WHERE area = %s AND status = 'active'
ORDER BY started_at DESC, id DESC
LIMIT 1
"""

SQL_LIST_UNRESOLVED_TICKETS = """
SELECT
    t.id,
    t.customer_id,
    t.category,
    t.status,
    t.priority,
    t.summary,
    t.outage_id,
    t.created_at,
    t.updated_at,
    e.kind AS latest_event_kind,
    e.note AS latest_event_note,
    e.at AS latest_event_at
FROM tickets t
LEFT JOIN LATERAL (
    SELECT kind, note, at
    FROM ticket_events te
    WHERE te.ticket_id = t.id
    ORDER BY at DESC, id DESC
    LIMIT 1
) e ON TRUE
WHERE t.customer_id = %s AND t.status <> 'resolved'
ORDER BY t.updated_at DESC, t.id DESC
"""

SQL_GET_TICKET_FOR_CUSTOMER = """
SELECT
    t.id,
    t.customer_id,
    t.category,
    t.status,
    t.priority,
    t.summary,
    t.outage_id,
    t.created_at,
    t.updated_at,
    e.kind AS latest_event_kind,
    e.note AS latest_event_note,
    e.at AS latest_event_at
FROM tickets t
LEFT JOIN LATERAL (
    SELECT kind, note, at
    FROM ticket_events te
    WHERE te.ticket_id = t.id
    ORDER BY at DESC, id DESC
    LIMIT 1
) e ON TRUE
WHERE t.id = %s AND t.customer_id = %s
"""

SQL_GET_CUSTOMER_FOR_TICKET = """
SELECT id, area, monthly_fee
FROM customers
WHERE id = %s
"""

SQL_GET_ACTIVE_OUTAGE_FOR_OPEN = """
SELECT id, area, started_at, eta, status, note
FROM outages
WHERE area = %s AND status = 'active'
ORDER BY started_at DESC, id DESC
LIMIT 1
"""

SQL_INSERT_TICKET = """
INSERT INTO tickets (customer_id, category, status, priority, summary, outage_id)
VALUES (%s, %s, 'open', %s, %s, %s)
ON CONFLICT (customer_id, category) WHERE status <> 'resolved'
DO NOTHING
RETURNING id, customer_id, category, status, priority, summary, outage_id, created_at, updated_at
"""

SQL_GET_UNRESOLVED_TICKET_FOR_CATEGORY = """
SELECT id, customer_id, category, status, priority, summary, outage_id, created_at, updated_at
FROM tickets
WHERE customer_id = %s AND category = %s AND status <> 'resolved'
ORDER BY created_at DESC, id DESC
LIMIT 1
"""

SQL_INSERT_TICKET_EVENT = """
INSERT INTO ticket_events (ticket_id, kind, note)
VALUES (%s, %s, %s)
"""

SQL_LOCK_TICKET_FOR_CREDIT = """
SELECT t.id, t.status, c.monthly_fee, c.area
FROM tickets t
JOIN customers c ON c.id = t.customer_id
WHERE t.id = %s AND t.customer_id = %s
FOR UPDATE OF t
"""

SQL_INSERT_CREDIT = """
INSERT INTO credits (ticket_id, customer_id, amount, approved_by)
VALUES (%s, %s, %s, %s)
RETURNING id, ticket_id, customer_id, amount, approved_by, created_at
"""

SQL_LIST_CREDITS_FOR_CUSTOMER = """
SELECT id, ticket_id, amount, approved_by, created_at
FROM credits
WHERE customer_id = %s
ORDER BY created_at DESC, id DESC
"""

SQL_COUNT_AREA_TICKETS_SINCE = """
SELECT count(*) AS count
FROM tickets t
JOIN customers c ON c.id = t.customer_id
WHERE c.area = %s AND t.created_at >= %s
"""

SQL_INSERT_OUTAGE = """
INSERT INTO outages (area, started_at, eta, status, note)
VALUES (%s, %s, %s, 'active', %s)
RETURNING id, area, started_at, eta, status, note
"""

SQL_COUNT_CUSTOMERS = "SELECT count(*) AS count FROM customers"
SQL_COUNT_OUTAGES = "SELECT count(*) AS count FROM outages"
SQL_COUNT_TICKETS = "SELECT count(*) AS count FROM tickets"
SQL_COUNT_TICKET_EVENTS = "SELECT count(*) AS count FROM ticket_events"
SQL_COUNT_CREDITS = "SELECT count(*) AS count FROM credits"


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RepositoryValidationError(f"{name}: must be a positive integer")
    return value


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RepositoryValidationError(f"{name}: must be an integer")
    return value


def _build_created_event_note(
    category: str,
    summary: str,
    outage_id: int | None,
    outage: dict[str, Any] | None,
) -> str:
    """Build the first ticket_events note (customer-facing facts live in the tool reply)."""

    base = "Opened by chat."
    if outage_id is not None:
        base += f" Linked to outage {outage_id}."
    return base


class SukoonRepository:
    """Data access for customers, outages, tickets, events, and credits."""

    def __init__(self, connection_factory: ConnectionFactory) -> None:
        self._connection_factory = connection_factory

    @classmethod
    def from_url(cls, database_url: str) -> "SukoonRepository":
        return cls(functools.partial(db.connect, database_url))

    # -- reads -------------------------------------------------------------

    def find_customer_by_phone(self, phone: str) -> Customer | None:
        if not isinstance(phone, str):
            raise RepositoryValidationError("phone: must be text")
        cleaned = phone.strip()
        if not cleaned or len(cleaned) > MAX_PHONE_LENGTH:
            raise RepositoryValidationError("phone: invalid length")
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    cur.execute(SQL_FIND_CUSTOMER_BY_PHONE, (cleaned,))
                    row = cur.fetchone()
                    return Customer.model_validate(row) if row else None
        except RepositoryValidationError:
            raise
        except Exception as exc:  # noqa: BLE001 - sanitized boundary
            self._raise_sanitized("find_customer_by_phone", exc)

    def get_customer(self, customer_id: int) -> Customer | None:
        cid = _require_positive_int(customer_id, "customer_id")
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    cur.execute(SQL_GET_CUSTOMER, (cid,))
                    row = cur.fetchone()
                    return Customer.model_validate(row) if row else None
        except RepositoryValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("get_customer", exc)

    def find_active_outage(self, area: str) -> Outage | None:
        if not isinstance(area, str):
            raise RepositoryValidationError("area: must be text")
        cleaned = area.strip()
        if not cleaned or len(cleaned) > MAX_AREA_LENGTH:
            raise RepositoryValidationError("area: invalid length")
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    cur.execute(SQL_FIND_ACTIVE_OUTAGE, (cleaned,))
                    row = cur.fetchone()
                    return Outage.model_validate(row) if row else None
        except RepositoryValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("find_active_outage", exc)

    def list_unresolved_tickets(self, customer_id: int) -> list[TicketView]:
        cid = _require_positive_int(customer_id, "customer_id")
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    cur.execute(SQL_LIST_UNRESOLVED_TICKETS, (cid,))
                    rows = cur.fetchall() or []
                    return [TicketView.model_validate(row) for row in rows]
        except RepositoryValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("list_unresolved_tickets", exc)

    def get_ticket_for_customer(self, customer_id: int, ticket_id: int) -> TicketView | None:
        cid = _require_positive_int(customer_id, "customer_id")
        tid = _require_positive_int(ticket_id, "ticket_id")
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    # Ownership is enforced in SQL: both id and customer_id must match.
                    cur.execute(SQL_GET_TICKET_FOR_CUSTOMER, (tid, cid))
                    row = cur.fetchone()
                    return TicketView.model_validate(row) if row else None
        except RepositoryValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("get_ticket_for_customer", exc)

    # -- writes ------------------------------------------------------------

    def open_or_reuse_ticket(
        self,
        customer_id: int,
        category: str,
        summary: str,
    ) -> TicketOpenResult:
        """Atomically open a ticket or reuse the unresolved one for the category.

        The partial unique index backs ``ON CONFLICT ... WHERE status <> 'resolved'``.
        The ticket and its initial event are written in one transaction.
        """

        cid = _require_positive_int(customer_id, "customer_id")
        if not isinstance(category, str) or category not in TICKET_CATEGORIES:
            raise RepositoryValidationError("category: unsupported value")
        if not isinstance(summary, str):
            raise RepositoryValidationError("summary: must be text")
        cleaned_summary = summary.strip()
        if not cleaned_summary or len(cleaned_summary) > MAX_SUMMARY_LENGTH:
            raise RepositoryValidationError("summary: must be 1-500 characters")

        try:
            with self._connection_factory() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute(SQL_GET_CUSTOMER_FOR_TICKET, (cid,))
                        customer = cur.fetchone()
                        if customer is None:
                            raise RepositoryValidationError("customer: not found")
                        area = customer["area"]
                        monthly_fee = int(customer["monthly_fee"])

                        cur.execute(SQL_GET_ACTIVE_OUTAGE_FOR_OPEN, (area,))
                        active_outage = cur.fetchone()
                        outage_id = int(active_outage["id"]) if active_outage else None
                        priority = "high" if category == "no_internet" and outage_id is not None else "normal"

                        cur.execute(
                            SQL_INSERT_TICKET,
                            (cid, category, priority, cleaned_summary, outage_id),
                        )
                        inserted = cur.fetchone()

                        if inserted is not None:
                            ticket_id = int(inserted["id"])
                            status = inserted["status"]
                            is_new = True
                            result_summary = inserted["summary"]
                            result_outage_id = inserted["outage_id"]
                            event_note = _build_created_event_note(
                                category,
                                cleaned_summary,
                                result_outage_id,
                                active_outage if result_outage_id == outage_id else None,
                            )
                            cur.execute(SQL_INSERT_TICKET_EVENT, (ticket_id, "opened", event_note))
                            if result_outage_id is not None and result_outage_id == outage_id and active_outage:
                                outage_eta = active_outage["eta"]
                            else:
                                outage_eta = None
                        else:
                            cur.execute(SQL_GET_UNRESOLVED_TICKET_FOR_CATEGORY, (cid, category))
                            existing = cur.fetchone()
                            if existing is None:
                                raise RepositoryError("ticket conflict without an unresolved row")
                            ticket_id = int(existing["id"])
                            status = existing["status"]
                            is_new = False
                            result_summary = existing["summary"]
                            result_outage_id = existing["outage_id"]
                            if (
                                result_outage_id is not None
                                and active_outage is not None
                                and int(result_outage_id) == outage_id
                            ):
                                outage_eta = active_outage["eta"]
                            else:
                                outage_eta = None

                        return TicketOpenResult(
                            ticket_id=ticket_id,
                            is_new=is_new,
                            category=category,
                            status=status,
                            summary=result_summary,
                            outage_id=result_outage_id,
                            outage_eta=outage_eta,
                            customer_area=area,
                            monthly_fee=monthly_fee,
                        )
        except (RepositoryValidationError, RepositoryError):
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("open_or_reuse_ticket", exc)

    def issue_credit(
        self,
        customer_id: int,
        ticket_id: int,
        amount: int,
        approved_by: str,
    ) -> CreditResult:
        """Record a staff-approved credit after ownership and cap checks.

        Returns a controlled rejection result (never raises for business rule
        failures) so tool callers can report the rejection to the model.
        """

        cid = _require_positive_int(customer_id, "customer_id")
        tid = _require_positive_int(ticket_id, "ticket_id")
        amt = _require_int(amount, "amount")

        if not isinstance(approved_by, str) or not approved_by.strip():
            return CreditResult(
                ok=False,
                ticket_id=tid,
                amount=amt,
                reason="approval_required",
            )
        approver = approved_by.strip()
        if len(approver) > MAX_APPROVER_LENGTH:
            raise RepositoryValidationError("approved_by: invalid length")

        # Non-positive amounts are rejected before any SQL executes.
        if amt <= 0:
            return CreditResult(
                ok=False,
                ticket_id=tid,
                amount=amt,
                reason="invalid_amount",
            )

        try:
            with self._connection_factory() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        # Lock the owned ticket and read the fee in the same statement.
                        cur.execute(SQL_LOCK_TICKET_FOR_CREDIT, (tid, cid))
                        row = cur.fetchone()
                        if row is None:
                            return CreditResult(
                                ok=False,
                                ticket_id=tid,
                                amount=amt,
                                reason="not_found_or_unauthorized",
                            )
                        monthly_fee = int(row["monthly_fee"])
                        if amt > monthly_fee:
                            return CreditResult(
                                ok=False,
                                ticket_id=tid,
                                amount=amt,
                                reason="exceeds_monthly_fee",
                            )
                        cur.execute(SQL_INSERT_CREDIT, (tid, cid, amt, approver))
                        inserted = cur.fetchone()
                        if inserted is None:
                            raise RepositoryError("credit insert returned no row")
                        return CreditResult(
                            ok=True,
                            credit_id=int(inserted["id"]),
                            ticket_id=int(inserted["ticket_id"]),
                            amount=int(inserted["amount"]),
                            approved_by=inserted["approved_by"],
                        )
        except (RepositoryValidationError, RepositoryError):
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("issue_credit", exc)

    # -- bill explainer / outage detection (Stretch B and D) ---------------

    def list_credits_for_customer(self, customer_id: int) -> list[CreditRecord]:
        cid = _require_positive_int(customer_id, "customer_id")
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    cur.execute(SQL_LIST_CREDITS_FOR_CUSTOMER, (cid,))
                    rows = cur.fetchall() or []
                    return [CreditRecord.model_validate(row) for row in rows]
        except RepositoryValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("list_credits_for_customer", exc)

    def count_area_tickets_since(self, area: str, since: datetime) -> int:
        if not isinstance(area, str) or not area.strip() or len(area) > MAX_AREA_LENGTH:
            raise RepositoryValidationError("area: invalid length")
        if not isinstance(since, datetime):
            raise RepositoryValidationError("since: must be a datetime")
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    cur.execute(SQL_COUNT_AREA_TICKETS_SINCE, (area.strip(), since))
                    row = cur.fetchone()
                    return int(row["count"]) if row else 0
        except RepositoryValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("count_area_tickets_since", exc)

    def create_outage(
        self,
        area: str,
        note: str,
        *,
        started_at: datetime,
        eta: datetime | None = None,
    ) -> Outage:
        if not isinstance(area, str) or not area.strip() or len(area) > MAX_AREA_LENGTH:
            raise RepositoryValidationError("area: invalid length")
        if not isinstance(note, str) or not note.strip() or len(note) > 500:
            raise RepositoryValidationError("note: must be 1-500 characters")
        try:
            with self._connection_factory() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute(
                            SQL_INSERT_OUTAGE,
                            (area.strip(), started_at, eta, note.strip()),
                        )
                        row = cur.fetchone()
                        if row is None:
                            raise RepositoryError("outage insert returned no row")
                        return Outage.model_validate(row)
        except (RepositoryValidationError, RepositoryError):
            raise
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("create_outage", exc)

    # -- diagnostics -------------------------------------------------------

    def count_rows(self) -> dict[str, int]:
        """Counts for the five application tables only (checkpoint tables excluded)."""

        statements = (
            ("customers", SQL_COUNT_CUSTOMERS),
            ("outages", SQL_COUNT_OUTAGES),
            ("tickets", SQL_COUNT_TICKETS),
            ("ticket_events", SQL_COUNT_TICKET_EVENTS),
            ("credits", SQL_COUNT_CREDITS),
        )
        try:
            with self._connection_factory() as conn:
                with conn.cursor() as cur:
                    counts: dict[str, int] = {}
                    for table, statement in statements:
                        cur.execute(statement)
                        row = cur.fetchone()
                        counts[table] = int(row["count"]) if row else 0
                    return counts
        except Exception as exc:  # noqa: BLE001
            self._raise_sanitized("count_rows", exc)

    @staticmethod
    def _raise_sanitized(operation: str, exc: Exception) -> None:
        logger.warning("repository_error operation=%s error_type=%s", operation, type(exc).__name__)
        raise RepositoryError(f"database operation failed: {operation}") from None
