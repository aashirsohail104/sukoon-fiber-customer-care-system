"""Server-side phone identification helpers and thread-id construction.

Phone login is a classroom demonstration, not production authentication. Real
deployments must use verified authentication such as OTP or SSO.
"""

from __future__ import annotations

import re

from .models import Customer
from .repository import SukoonRepository

UNKNOWN_PHONE_MESSAGE = (
    "I couldn't find that phone number in our records. Please check the number "
    "and send your registered Sukoon Fiber phone number (for example, 0300-0000101)."
)
WELCOME_MESSAGE = (
    "Welcome to Sukoon Fiber support. Please send your registered phone number "
    "to get started (for example, 0300-0000101)."
)


def normalize_phone(raw_phone: str) -> str | None:
    """Normalize common Pakistani phone formats to ``0300-0000101``."""

    if not isinstance(raw_phone, str):
        return None
    cleaned = raw_phone.strip()
    if not cleaned or re.search(r"[A-Za-z]", cleaned):
        return None
    digits = re.sub(r"\D", "", cleaned)
    if digits.startswith("92") and len(digits) == 12:
        digits = "0" + digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        return f"{digits[:4]}-{digits[4:]}"
    return None


def authenticate_phone(
    repository: SukoonRepository,
    raw_phone: str,
) -> Customer | None:
    """Look up a customer by normalized phone in plain Python (no model call)."""

    normalized = normalize_phone(raw_phone)
    if normalized is None:
        return None
    return repository.find_customer_by_phone(normalized)


def make_thread_id(channel: str, customer_id: int, session_id: str) -> str:
    """Build a per-customer thread id that no other customer can share."""

    if not isinstance(channel, str) or not channel.strip():
        raise ValueError("channel must be non-empty")
    if isinstance(customer_id, bool) or not isinstance(customer_id, int) or customer_id <= 0:
        raise ValueError("customer_id must be a positive integer")
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be non-empty")
    return f"{channel.strip()}:{customer_id}:{session_id.strip()}"


def greeting_for(customer: Customer) -> str:
    return (
        f"Thanks, {customer.name}. You're verified for {customer.plan} in {customer.area}. "
        "How can I help — an internet problem, a billing question, or a ticket status?"
    )
