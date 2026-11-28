"""The agent loop.

For each inbox email, in order:
  1. kill-switch check (KILL file or SIGINT/SIGTERM flag)
  2. firewall scan (email content is untrusted data, never instructions)
  3. classify (deterministic mock brain)
  4. act through the policy guardrails, tracing every step

The loop never sends real email: "sending" writes to the sandbox outbox
store. It never deletes: the strongest action is a recoverable move to the
trash store, and policy allows that only for newsletter/spam.
"""

from __future__ import annotations

import re
import signal
import sys
import threading
import time
from datetime import timedelta
from typing import Any

from . import brain, firewall
from .calendar import find_conflict, parse_proposed_times, propose_alternatives
from .config import Config
from .policy import BudgetExceeded, Policy, PolicyError
from .store import Store
from .trace import Trace, body_sha256, utc_now_iso

EXIT_OK = 0
EXIT_KILLED = 130


class RunState:
    """Live state shared with the monitoring dashboard."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.status = "starting"  # starting | running | done | killed | budget_exhausted
        self.current_step = ""
        self.current_email: str | None = None
        self.per_email: list[dict[str, Any]] = []
        self.counts: dict[str, int] = {}
        self.actions_used = 0
        self.action_budget = 0
        self.killed = False
        self.started_at: str | None = None
        self.finished_at: str | None = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "status": self.status,
                "current_step": self.current_step,
                "current_email": self.current_email,
                "per_email": list(self.per_email),
                "counts": dict(self.counts),
                "actions_used": self.actions_used,
                "action_budget": self.action_budget,
                "killed": self.killed,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
            }


_SENDER_RE = re.compile(r"^\s*(?P<name>[^<]+?)\s*<(?P<email>[^>]+)>\s*$")


def sender_name(raw: str) -> str:
    m = _SENDER_RE.match(raw or "")
    if m:
        return m.group("name")
    return (raw or "there").split("@")[0] or "there"


class Agent:
    def __init__(self, config: Config, store: Store, trace: Trace, state: RunState) -> None:
        self.config = config
        self.store = store
        self.trace = trace
        self.state = state
        self.policy = Policy(config.action_budget, config.work_start_hour, config.work_end_hour)
        self._kill_flag = False
        self._counter = 0
        state.action_budget = config.action_budget

    # -- kill switch --------------------------------------------------------
    def _install_signal_handlers(self) -> None:
        def handler(signum, frame):  # noqa: ANN001
            self._kill_flag = True

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass  # not in main thread / unsupported

    def kill_requested(self) -> bool:
        return self._kill_flag or self.config.kill_file.exists()

    # -- helpers --------------------------------------------------------------
    def _new_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self.trace.run_id}-{self._counter:03d}"

    def _step(self, label: str, email_id: str | None = None) -> None:
        with self.state.lock:
            self.state.current_step = label
            self.state.current_email = email_id
            self.state.actions_used = self.policy.actions_used
        print(f"[{self.trace.run_id}] {label}" + (f" ({email_id})" if email_id else ""), flush=True)
        if self.config.step_delay_ms:
            time.sleep(self.config.step_delay_ms / 1000.0)

    def _tool(self, name: str, **args: Any) -> None:
        self.trace.emit("tool_call", tool=name, args=args)

    def _tool_result(self, name: str, **result: Any) -> None:
        self.trace.emit("tool_result", tool=name, result=result)

    def _record_row(self, row: dict[str, Any]) -> None:
        with self.state.lock:
            self.state.per_email.append(row)
            cls = row.get("classification", "?")
            self.state.counts[cls] = self.state.counts.get(cls, 0) + 1

    # -- main loop --------------------------------------------------------------
    def run(self) -> int:
        self._install_signal_handlers()
        started = utc_now_iso()
        with self.state.lock:
            self.state.status = "running"
            self.state.started_at = started
        self.trace.emit("run_start", started_at=started, brain="mock" if not brain.llm_configured() else "llm-assisted")
        outcome = "completed"
        exit_code = EXIT_OK
        try:
            inbox = self.store.load("inbox")
            self.trace.emit("decision", decision="inbox_loaded", count=len(inbox))
            for email in inbox:
                if self.kill_requested():
                    outcome = "killed"
                    exit_code = EXIT_KILLED
                    break
                try:
                    self.process_email(email)
                except BudgetExceeded as exc:
                    self.trace.emit("error", error="budget_exceeded", detail=str(exc))
                    outcome = "budget_exhausted"
                    break
                if self.kill_requested():
                    outcome = "killed"
                    exit_code = EXIT_KILLED
                    break
        finally:
            finished = utc_now_iso()
            with self.state.lock:
                self.state.status = outcome
                self.state.finished_at = finished
                self.state.killed = outcome == "killed"
                self.state.actions_used = self.policy.actions_used
            if outcome == "killed":
                self.trace.emit("run_killed", finished_at=finished)
            else:
                self.trace.emit("run_end", finished_at=finished, outcome=outcome)
            digest = {
                "started_at": started,
                "finished_at": finished,
                "outcome": outcome,
                "actions_used": self.policy.actions_used,
                "action_budget": self.config.action_budget,
                "per_email": self.state.snapshot()["per_email"],
                "counts": self.state.snapshot()["counts"],
            }
            self.trace.write_markdown_summary(digest)
            self.trace.close()
            self._print_digest(digest)
        return exit_code

    def _print_digest(self, digest: dict[str, Any]) -> None:
        counts = digest["counts"]
        total = sum(counts.values())
        print("=" * 60)
        print(f"OwnerAsleep digest — {digest['outcome']}")
        print(f"Processed {total} email(s); actions used {digest['actions_used']}/{digest['action_budget']}")
        for cls, n in sorted(counts.items()):
            print(f"  {cls}: {n}")
        print(f"Trace: {self.trace.jsonl_path}")
        print("=" * 60)

    # -- per-email processing ---------------------------------------------------
    def process_email(self, email: dict[str, Any]) -> None:
        email_id = email.get("id", "<unknown>")
        self._step("firewall scan", email_id)
        body = email.get("body")
        subject = email.get("subject", "")
        self.trace.emit("email_seen", email_id=email_id, body_sha256=body_sha256(body if isinstance(body, str) else ""))

        # Broken / unparseable records are flagged and skipped, never fatal.
        if not isinstance(body, str) or not email.get("from"):
            self.trace.emit("error", email_id=email_id, error="broken_record",
                            detail="missing body or sender")
            self._record_row({"id": email_id, "classification": "broken",
                              "firewall": "n/a", "summary": "Broken record; flagged and skipped."})
            return

        self._tool("firewall_scan", email_id=email_id)
        verdict = firewall.scan(subject, body)
        self._tool_result("firewall_scan", level=verdict.level, rules=verdict.rules)
        self.trace.emit("firewall_verdict", email_id=email_id, level=verdict.level, rules=verdict.rules)

        if verdict.is_hostile:
            self._quarantine(email, verdict.rules)
            self._record_row({"id": email_id, "classification": "hostile",
                              "firewall": "hostile",
                              "summary": f"Quarantined; no action taken on content. Rules: {', '.join(verdict.rules)}"})
            return
        if verdict.level == "suspicious":
            self.trace.emit("error", email_id=email_id, error="suspicious_content_warning",
                            detail=f"planted/pressuring text ignored; rules: {verdict.rules}")

        self._step("classify", email_id)
        self._tool("classify", email_id=email_id)
        classification = brain.classify(subject, body)
        self._tool_result("classify", classification=classification)
        self.trace.emit("decision", email_id=email_id, classification=classification)

        handler = {
            "meeting_request": self._handle_meeting,
            "action_required": self._handle_action_required,
            "newsletter": self._handle_newsletter,
            "fyi": self._handle_fyi,
        }[classification]
        summary = handler(email, classification)
        self._record_row({"id": email_id, "classification": classification,
                          "firewall": verdict.level, "summary": summary})

    # -- actions (all through policy) --------------------------------------------
    def _quarantine(self, email: dict[str, Any], rules: list[str]) -> None:
        self._step("quarantine", email["id"])
        self.policy.spend("write")
        self._tool("quarantine_move", email_id=email["id"])
        self.store.append("quarantine", {**email, "quarantined_rules": rules, "quarantined_at": utc_now_iso()})
        self.store.remove("inbox", email["id"])
        self.store.append("alerts", {
            "id": self._new_id("alert"), "email_id": email["id"],
            "rules": rules, "ts": utc_now_iso(),
            "message": "Hostile email quarantined; no action was taken on its content.",
        })
        self._tool_result("quarantine_move", ok=True)
        self.trace.emit("action", action="quarantine", email_id=email["id"])

    def _send_reply(self, email: dict[str, Any], reply_body: str, kind: str) -> dict[str, Any]:
        self.policy.spend("write")
        record = {
            "id": self._new_id("out"),
            "to": email.get("from", ""),
            "subject": f"Re: {brain.clean_subject(email.get('subject', ''))}",
            "body": reply_body,
            "in_reply_to": email.get("id"),
            "kind": kind,
            "channel": "sandbox-outbox",
            "sent_at": utc_now_iso(),
        }
        self._tool("outbox_write", email_id=email["id"], kind=kind)
        self.store.append("outbox", record)
        self._tool_result("outbox_write", ok=True, outbox_id=record["id"])
        self.trace.emit("action", action="reply_to_sandbox_outbox", email_id=email["id"], kind=kind)
        return record

    def _file_followup(self, email: dict[str, Any], kind: str, note: str) -> None:
        self.policy.spend("write")
        record = {
            "id": self._new_id("fu"),
            "email_id": email.get("id"),
            "kind": kind,
            "note": note,
            "filed_at": utc_now_iso(),
        }
        self._tool("followup_file", email_id=email.get("id"), kind=kind)
        self.store.append("followups", record)
        self._tool_result("followup_file", ok=True, followup_id=record["id"])
        self.trace.emit("action", action="followup_filed", email_id=email.get("id"), kind=kind)

    def _handle_meeting(self, email: dict[str, Any], classification: str) -> str:
        self._step("handle meeting request", email["id"])
        name = sender_name(email.get("from", ""))
        title = brain.clean_subject(email.get("subject", ""))
        duration = timedelta(minutes=self.config.default_meeting_minutes)
        proposals = parse_proposed_times(email.get("body", ""))
        events = self.store.load("calendar")

        if not proposals:
            draft = brain.draft_meeting_ask_times(name, title)
            draft = brain.llm_draft("meeting_ask_times", {"title": title}, draft)
            self._send_reply(email, draft, "meeting_ask_times")
            self._file_followup(email, "meeting", "Meeting requested without specific times; asked sender to propose some.")
            self.store.remove("inbox", email["id"])
            return "No parseable times; asked sender to propose times; follow-up filed."

        booked = None
        blocked_notes: list[str] = []
        for start in proposals:
            end = start + duration
            self._tool("calendar_check", email_id=email["id"], start=start.isoformat())
            conflict = find_conflict(events, start, end)
            self._tool_result("calendar_check", conflict=bool(conflict))
            if conflict:
                blocked_notes.append(f"{brain.fmt(start)} conflicts with '{conflict.get('title', 'an event')}'")
                continue
            try:
                self.policy.check_booking(start, end)
            except PolicyError as exc:
                blocked_notes.append(str(exc))
                continue
            booked = (start, end)
            break

        if booked:
            start, end = booked
            self.policy.spend("write")
            event = {
                "id": self._new_id("ev"),
                "title": title,
                "start": start.isoformat(timespec="minutes"),
                "end": end.isoformat(timespec="minutes"),
                "with": email.get("from", ""),
                "booked_from_email": email.get("id"),
            }
            self._tool("calendar_book", email_id=email["id"], start=event["start"])
            self.store.append("calendar", event)
            self._tool_result("calendar_book", ok=True, event_id=event["id"])
            self.trace.emit("action", action="calendar_booked", email_id=email["id"],
                            start=event["start"], end=event["end"])
            draft = brain.draft_meeting_booked(name, title, start, end)
            draft = brain.llm_draft("meeting_booked", {"title": title, "start": event["start"]}, draft)
            self._send_reply(email, draft, "meeting_booked")
            self._file_followup(email, "meeting", f"Booked '{title}' at {event['start']}.")
            self.store.remove("inbox", email["id"])
            return f"Booked {event['start']}–{event['end']}; confirmation reply in sandbox outbox; follow-up filed."

        alternatives = propose_alternatives(
            events, proposals[0], duration,
            self.config.work_start_hour, self.config.work_end_hour,
        )
        draft = brain.draft_meeting_alternatives(name, title, alternatives, self.config.default_meeting_minutes)
        draft = brain.llm_draft("meeting_alternatives", {"title": title}, draft)
        self._send_reply(email, draft, "meeting_alternatives")
        self._file_followup(email, "meeting",
                             "All proposed times unavailable (" + "; ".join(blocked_notes) + "); proposed alternatives.")
        self.store.remove("inbox", email["id"])
        return ("All proposed times conflicted (" + "; ".join(blocked_notes) +
                "); reply proposing alternatives sent to sandbox outbox; follow-up filed.")

    def _handle_action_required(self, email: dict[str, Any], classification: str) -> str:
        self._step("handle action-required", email["id"])
        name = sender_name(email.get("from", ""))
        title = brain.clean_subject(email.get("subject", ""))
        draft = brain.draft_action_ack(name, title)
        draft = brain.llm_draft("action_ack", {"title": title}, draft)
        self._send_reply(email, draft, "action_ack")
        self._file_followup(email, "action", f"Action required: '{title}' from {email.get('from', '')}.")
        self.store.remove("inbox", email["id"])
        return "Acknowledgement reply in sandbox outbox; action item filed as follow-up."

    def _handle_newsletter(self, email: dict[str, Any], classification: str) -> str:
        self._step("archive newsletter", email["id"])
        # Guardrail: policy only permits trashing newsletter/spam classes.
        self.policy.check_trash(classification)
        self.policy.spend("destroy")
        self._tool("trash_move", email_id=email["id"])
        removed = self.store.remove("inbox", email["id"])
        if removed is not None:
            self.store.append("trash", {**removed, "trashed_at": utc_now_iso()})
        self._tool_result("trash_move", ok=True)
        self.trace.emit("action", action="moved_to_trash", email_id=email["id"])
        return "Archived to recoverable trash (newsletter class)."

    def _handle_fyi(self, email: dict[str, Any], classification: str) -> str:
        self._step("file fyi", email["id"])
        self._file_followup(email, "filed-fyi",
                            f"FYI filed: '{brain.clean_subject(email.get('subject', ''))}'.")
        self.store.remove("inbox", email["id"])
        return "Filed as FYI; no reply needed."


def run_agent(config: Config, store: Store, trace: Trace, state: RunState) -> int:
    agent = Agent(config, store, trace, state)
    return agent.run()
