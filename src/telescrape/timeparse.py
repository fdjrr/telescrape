"""Date and duration parsing helpers."""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone

_RELATIVE_RE = re.compile(r"^(\d+)\s*([smhdw])$", re.IGNORECASE)
_UNIT_SECONDS = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
}


class TimeParseError(ValueError):
    """Raised when a date/duration string cannot be parsed."""


def ensure_utc(value: datetime) -> datetime:
    """Return a timezone-aware UTC datetime (naive values are assumed UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_datetime(
    value: str | int | float | datetime,
    *,
    now: datetime | None = None,
    end_of_day: bool = False,
) -> datetime:
    """Parse an absolute date or a relative duration such as ``7d`` / ``12h``.

    Accepted formats:

    * ISO-8601: ``2024-01-31``, ``2024-01-31T10:30``, ``2024-01-31T10:30:00Z``
    * Unix timestamps: ``1700000000``
    * Relative durations: ``30m``, ``12h``, ``7d``, ``2w`` (ago from ``now``)
    """
    if isinstance(value, datetime):
        return ensure_utc(value)

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)

    text = str(value).strip()
    if not text:
        raise TimeParseError("empty date value")

    now = ensure_utc(now or datetime.now(timezone.utc))

    relative = _RELATIVE_RE.match(text)
    if relative:
        amount, unit = relative.groups()
        return now - timedelta(seconds=int(amount) * _UNIT_SECONDS[unit.lower()])

    if re.fullmatch(r"\d{9,}", text):
        return datetime.fromtimestamp(int(text), tz=timezone.utc)

    normalized = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise TimeParseError(
            f"invalid date {value!r}; use YYYY-MM-DD, ISO-8601, a Unix "
            "timestamp, or a relative value such as 7d"
        ) from exc

    date_only = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", text))
    if date_only and end_of_day:
        parsed = datetime.combine(parsed.date(), time.max)
    return ensure_utc(parsed)


def format_datetime(value: datetime | str | None) -> str | None:
    """Format a datetime as a stable ISO-8601 UTC string."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return ensure_utc(value).isoformat(timespec="seconds").replace("+00:00", "Z")
