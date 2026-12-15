"""Injectable clock, timezone helpers, and technician visit-window policy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "Asia/Karachi"
VISIT_START_HOUR = 9
VISIT_END_HOUR = 21


class Clock(Protocol):
    """Minimal clock interface so tests can inject deterministic time."""

    def now(self) -> datetime: ...


class SystemClock:
    """UTC wall clock."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:
    """Deterministic clock for tests and scripted demos."""

    def __init__(self, instant: datetime) -> None:
        if instant.tzinfo is None:
            raise ValueError("FixedClock requires a timezone-aware datetime")
        self._instant = instant

    def now(self) -> datetime:
        return self._instant


def ensure_aware(value: datetime) -> datetime:
    """Treat naive datetimes as UTC; leave aware datetimes untouched."""

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def to_local(value: datetime, timezone_name: str = DEFAULT_TIMEZONE) -> datetime:
    return ensure_aware(value).astimezone(ZoneInfo(timezone_name))


def format_datetime(value: datetime | None, timezone_name: str = DEFAULT_TIMEZONE) -> str | None:
    """Human-readable local timestamp, e.g. ``Tue 15 Dec 2026, 08:30 PM PKT``."""

    if value is None:
        return None
    return to_local(value, timezone_name).strftime("%a %d %b %Y, %I:%M %p %Z")


@dataclass(frozen=True)
class VisitAvailability:
    available_today: bool
    text: str


def visit_availability(
    now: datetime,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> VisitAvailability:
    """Compute technician visit availability for the local day.

    Technicians are available 09:00–21:00 local time (09:00 inclusive,
    21:00 exclusive). Outside that window a visit may only be promised for
    the next morning from 09:00.
    """

    local = to_local(now, timezone_name)
    minutes = local.hour * 60 + local.minute
    if VISIT_START_HOUR * 60 <= minutes < VISIT_END_HOUR * 60:
        return VisitAvailability(
            available_today=True,
            text=(
                "Technicians are available today until 9:00 PM. "
                "A visit may be arranged today if needed."
            ),
        )
    return VisitAvailability(
        available_today=False,
        text=(
            "Technicians are unavailable now. Never promise a visit today; "
            "say a visit can be arranged for the next morning from 9:00 AM."
        ),
    )
