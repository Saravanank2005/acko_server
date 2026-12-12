"""Date/time arithmetic — the highest-risk code in the system (business-rules.md §1, AGE-1).

All timestamps are IST-naive ISO strings. Operators follow the official wording:
"more than" = strict >, "less than" = strict <, "at least" = >=.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

IST = timezone_offset = timedelta(hours=5, minutes=30)


def ist_now() -> str:
    """Wall-clock IST as a naive ISO string (used by the scheduler, never by tests)."""
    return (datetime.utcnow() + IST).strftime("%Y-%m-%dT%H:%M:%S")


def parse_date(value: str) -> date:
    return date.fromisoformat(value[:10])


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


def age_full_months(first_registration: str, incident: str) -> int:
    """AGE-1: full months from first_registration_date to incident_date.

    "A month counts as complete only when the day of the month has been reached."
    Month-end registrations: the calendar comparison below treats e.g. reg
    2026-01-31 vs incident 2026-02-28 as 0 complete months (day 28 < 31) — the
    documented interim interpretation (AMBIG-09).
    """
    reg, inc = parse_date(first_registration), parse_date(incident)
    months = (inc.year - reg.year) * 12 + (inc.month - reg.month)
    if inc.day < reg.day:
        months -= 1
    return max(months, 0)


def days_between(start: str, end: str) -> int:
    """Calendar-date difference in days (times of day ignored) — used by the
    day-based flags (EARLY_CLAIM, LATE_INTIMATION, DUPLICATE_SUSPECTED)."""
    return (parse_date(end) - parse_date(start)).days


def hours_between(start_ts: str, end_ts: str) -> float:
    """Full elapsed hours between two naive timestamps — used by the hour-based
    SLA rules (72h / 48h)."""
    return (parse_ts(end_ts) - parse_ts(start_ts)).total_seconds() / 3600.0
