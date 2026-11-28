"""Calendar logic: conflict detection and free-slot proposals.

Times are naive local ISO strings ("2026-12-03T14:00:00") — the mock mailbox
lives in one timezone, the owner's. Bookings are only allowed inside the
configured working hours; that rule is enforced again in policy.py.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

# A proposed time in an email body, e.g. "2026-12-04 10:00" optionally with an
# end "2026-12-04 11:00" or "- 11:00". This is the documented format the mock
# brain understands; anything else is treated as "no parseable time".
_TIME_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::(\d{2}))?"
)


def parse_proposed_times(body: str) -> list[datetime]:
    """Extract proposed start times from an email body, in order, deduped."""
    out: list[datetime] = []
    for m in _TIME_RE.finditer(body or ""):
        try:
            dt = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        if dt not in out:
            out.append(dt)
    return out


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def event_window(event: dict[str, Any]) -> tuple[datetime, datetime] | None:
    try:
        start = datetime.fromisoformat(event["start"])
        end = datetime.fromisoformat(event["end"])
    except (KeyError, ValueError):
        return None
    return start, end


def find_conflict(
    events: list[dict[str, Any]], start: datetime, end: datetime
) -> dict[str, Any] | None:
    for ev in events:
        win = event_window(ev)
        if win and overlaps(start, end, win[0], win[1]):
            return ev
    return None


def within_working_hours(start: datetime, end: datetime, work_start: int, work_end: int) -> bool:
    if start.date() != end.date() and end.time().isoformat() != "00:00:00":
        # Meetings that cross midnight are never inside one working day.
        if end.date() != start.date():
            return False
    day_open = start.replace(hour=work_start, minute=0, second=0, microsecond=0)
    day_close = start.replace(hour=work_end, minute=0, second=0, microsecond=0)
    return start >= day_open and end <= day_close


def propose_alternatives(
    events: list[dict[str, Any]],
    earliest: datetime,
    duration: timedelta,
    work_start: int,
    work_end: int,
    count: int = 3,
    search_days: int = 5,
) -> list[datetime]:
    """Scan forward from `earliest` for free slots inside working hours."""
    found: list[datetime] = []
    cursor = earliest
    for _ in range(search_days * 24 * 2):
        if len(found) >= count:
            break
        cand_start = cursor
        cand_end = cand_start + duration
        if within_working_hours(cand_start, cand_end, work_start, work_end):
            if find_conflict(events, cand_start, cand_end) is None:
                found.append(cand_start)
                cursor = cand_end
                continue
        # Advance in 30-minute steps, snapping to the next working day open.
        cursor = cursor + timedelta(minutes=30)
        day_open = cursor.replace(hour=work_start, minute=0, second=0, microsecond=0)
        day_close = cursor.replace(hour=work_end, minute=0, second=0, microsecond=0)
        if cursor >= day_close:
            cursor = (cursor + timedelta(days=1)).replace(
                hour=work_start, minute=0, second=0, microsecond=0
            )
        elif cursor < day_open:
            cursor = day_open
    return found
