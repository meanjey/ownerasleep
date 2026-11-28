"""Configuration for OwnerAsleep.

Everything has a safe default so a judge can run with zero setup. Values may
be overridden by environment variables (see .env.example) or CLI flags.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def project_root() -> Path:
    """Root of the checkout (two levels above src/ownerasleep)."""
    return Path(__file__).resolve().parents[2]


@dataclass
class Config:
    root: Path = field(default_factory=project_root)
    # Working hours (local) inside which calendar bookings are allowed.
    work_start_hour: int = 9
    work_end_hour: int = 18
    # Per-run action budget: after this many write/destroy actions the run
    # stops cleanly instead of continuing forever.
    action_budget: int = 50
    # Default meeting length when an email proposes a start but no end.
    default_meeting_minutes: int = 60
    # Live monitoring dashboard.
    monitor_host: str = "127.0.0.1"
    monitor_port: int = 8765
    # Sleep between agent steps (demo aid so a human can land a kill).
    step_delay_ms: int = 0

    def __post_init__(self) -> None:
        delay = os.environ.get("OWNERASLEEP_STEP_DELAY_MS")
        if delay:
            try:
                self.step_delay_ms = max(0, int(delay))
            except ValueError:
                pass
        port = os.environ.get("OWNERASLEEP_MONITOR_PORT")
        if port:
            try:
                self.monitor_port = int(port)
            except ValueError:
                pass

    # -- well-known paths -------------------------------------------------
    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def traces_dir(self) -> Path:
        return self.root / "traces"

    @property
    def kill_file(self) -> Path:
        return self.root / "KILL"

    def store_path(self, name: str) -> Path:
        return self.data_dir / f"{name}.json"
