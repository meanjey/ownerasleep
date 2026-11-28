"""Guardrails, enforced in code (never in prompts).

Actions are classed read / write / destroy, and this module is the only way
the agent performs them:

  * "Sending" mail = appending to the local sandbox outbox store. There is
    no SMTP code path anywhere in this project.
  * Delete = move to a recoverable trash store, and ONLY for emails whose
    classification is newsletter or spam. Anything else raises PolicyError.
  * Calendar bookings must fall inside configured working hours.
  * Outbound network fetches by agent tools go through an allowlist that
    defaults to EMPTY (mock mode fetches nothing).
  * A per-run action budget caps write+destroy actions; exceeding it raises
    BudgetExceeded and the run stops cleanly.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .calendar import within_working_hours

READ = "read"
WRITE = "write"
DESTROY = "destroy"

TRASHABLE_CLASSES = {"newsletter", "spam"}


class PolicyError(Exception):
    """Raised when a guardrail refuses an action."""


class BudgetExceeded(Exception):
    """Raised when the per-run action budget is exhausted."""


class Policy:
    def __init__(self, action_budget: int, work_start_hour: int, work_end_hour: int,
                 fetch_allowlist: tuple[str, ...] = ()) -> None:
        self.action_budget = action_budget
        self.work_start_hour = work_start_hour
        self.work_end_hour = work_end_hour
        self.fetch_allowlist = fetch_allowlist
        self.actions_used = 0

    # -- budget ------------------------------------------------------------
    def spend(self, action_class: str) -> None:
        if action_class in (WRITE, DESTROY):
            if self.actions_used >= self.action_budget:
                raise BudgetExceeded(
                    f"action budget of {self.action_budget} exhausted"
                )
            self.actions_used += 1

    # -- specific guardrails -------------------------------------------------
    def check_trash(self, classification: str) -> None:
        if classification not in TRASHABLE_CLASSES:
            raise PolicyError(
                f"refusing to trash an email classified as {classification!r}; "
                f"only {sorted(TRASHABLE_CLASSES)} may be trashed"
            )

    def check_booking(self, start: datetime, end: datetime) -> None:
        if not within_working_hours(start, end, self.work_start_hour, self.work_end_hour):
            raise PolicyError(
                f"refusing booking {start.isoformat()}–{end.isoformat()}: outside "
                f"working hours {self.work_start_hour:02d}:00–{self.work_end_hour:02d}:00"
            )

    def check_fetch(self, url: str) -> None:
        if not any(url.startswith(prefix) for prefix in self.fetch_allowlist):
            raise PolicyError(f"outbound fetch blocked by allowlist: {url}")

    @staticmethod
    def describe_send() -> dict[str, Any]:
        return {"channel": "sandbox-outbox", "network": False}
