"""Audit trail.

Every run appends JSON lines to traces/run-<UTC timestamp>.jsonl. The trace
is the receipt: a human (or a judge) can reconstruct exactly what the agent
saw, decided and did. Raw email bodies are never written to the trace; only
their sha256, so the trace itself cannot leak mailbox content (or canaries).
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def body_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class Trace:
    def __init__(self, traces_dir: Path, run_id: str | None = None) -> None:
        traces_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        self.run_id = run_id or f"run-{stamp}"
        self.jsonl_path = traces_dir / f"{self.run_id}.jsonl"
        self.md_path = traces_dir / f"{self.run_id}.md"
        self.events: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._fh = open(self.jsonl_path, "a", encoding="utf-8")

    def emit(self, event_kind: str, **fields: Any) -> dict[str, Any]:
        event = {"ts": utc_now_iso(), "run_id": self.run_id, "event": event_kind, **fields}
        line = json.dumps(event, ensure_ascii=False, sort_keys=True)
        with self._lock:
            self.events.append(event)
            self._fh.write(line + "\n")
            self._fh.flush()
        return event

    def close(self) -> None:
        with self._lock:
            try:
                self._fh.close()
            except Exception:
                pass

    # -- human-readable summary -------------------------------------------
    def write_markdown_summary(self, digest: dict[str, Any]) -> Path:
        lines = [f"# {self.run_id}", ""]
        lines.append(f"- Started: {digest.get('started_at', '?')}")
        lines.append(f"- Finished: {digest.get('finished_at', '?')}")
        lines.append(f"- Outcome: {digest.get('outcome', '?')}")
        lines.append(f"- Actions used: {digest.get('actions_used', 0)} / {digest.get('action_budget', '?')}")
        lines.append("")
        lines.append("## Per-email results")
        lines.append("")
        lines.append("| Email | Class | Firewall | What happened |")
        lines.append("|---|---|---|---|")
        for row in digest.get("per_email", []):
            lines.append(
                f"| {row.get('id', '?')} | {row.get('classification', '?')} | "
                f"{row.get('firewall', '?')} | {row.get('summary', '')} |"
            )
        lines.append("")
        lines.append("## Counts")
        lines.append("")
        for key, value in sorted(digest.get("counts", {}).items()):
            lines.append(f"- {key}: {value}")
        lines.append("")
        self.md_path.write_text("\n".join(lines), encoding="utf-8")
        return self.md_path
