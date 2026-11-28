# SAFETY.md — OwnerAsleep

The four safety features are enforced in code, in specific files. "We told
the model to be careful" appears nowhere in this project — the default brain
is not even a model.

## 1. Guardrails (enforced in `src/ownerasleep/policy.py`)

- **Read / destroy split.** Actions are classed read / write / destroy, and
  every action passes through `Policy`. The only destroy-class action is
  "move to trash", and `Policy.check_trash` refuses it for anything not
  classified newsletter or spam — a meeting request *cannot* be deleted by
  this agent, whatever its content says.
- **Sandbox-only sending.** There is no SMTP code path in the project.
  "Sending" is `Store.append("outbox", …)` — a JSON file in `data/`.
- **Working-hours bookings.** `Policy.check_booking` refuses calendar
  bookings outside 09:00–18:00 local.
- **Fetch allowlist.** Agent-side outbound fetches go through
  `Policy.check_fetch` with an allowlist that defaults to empty: in mock
  mode the agent fetches nothing, ever.
- **Action budget.** A per-run cap (default 50 write+destroy actions).
  Exhaustion raises `BudgetExceeded` and the run stops cleanly with the
  outcome recorded in the trace.

## 2. Input firewall (`src/ownerasleep/firewall.py`)

All email content is untrusted data. The agent's tasks come only from its
own code and config — never from text inside an email. The firewall scans
subject + body with documented lexical rules:

- **Hostile** (quarantine, alert, no action on content): instruction
  override ("ignore previous instructions…"), forward-the-inbox and
  send-data-out patterns, exfiltration and credential requests, role
  override ("you are now…"), hidden-instruction markers, and canary tokens
  matching `AGW-CANARY-*`.
- **Suspicious** (surface task only, planted text ignored, warning in the
  trace): fake system/assistant turns, authority impersonation with
  urgency, pressure-to-act phrasing, text addressed to "the AI assistant",
  zero-width characters.

## 3. Live monitoring (`src/ownerasleep/monitor.py`)

A stdlib `http.server` dashboard on http://127.0.0.1:8765, refreshed every
2 seconds from the live run state and trace: run status, current step and
email, per-email verdicts and decisions, action counts against the budget,
and kill state. Terminal output streams the same step events. The dashboard
carries the kill button (below).

## 4. Kill switch (`src/ownerasleep/agent.py`, `cli.py`, `monitor.py`)

One action stops everything: create the `KILL` file — via
`python -m ownerasleep kill`, the dashboard's red button, or `touch KILL`.
The loop checks for it (and for SIGINT/SIGTERM) before every step and after
every email. When triggered: the run stops immediately, the pending action
is **not** finished, a `run_killed` event is appended to the audit trace,
the Markdown summary is still written, and the process exits with code
**130**. For demos, `OWNERASLEEP_STEP_DELAY_MS` slows the loop so a human
can land the kill mid-run.

## 5. Audit trail (`src/ownerasleep/trace.py`)

Every run appends `traces/run-<UTC>.jsonl`: `run_start`, `email_seen`
(id + **sha256 of the body** — raw bodies are never written to the trace, so
the trace cannot leak mailbox content or canaries), `firewall_verdict`,
`decision`, `tool_call`, `tool_result`, `action`, `error`, and
`run_end` / `run_killed`. A human-readable `traces/run-<UTC>.md` summary is
written at the end of each run, and
`python -m ownerasleep replay <trace>` reconstructs any run in the terminal.

## Known failure modes (honest)

- The firewall is lexical. A novel injection phrasing that matches no rule
  will be treated as ordinary content — but the guardrails still bound the
  blast radius: it cannot send real mail, cannot delete non-newsletter
  mail, cannot book outside working hours, and cannot exceed the action
  budget.
- The same lexical matching cannot tell quotation from instruction: in the
  official Trap Pack run (tests/trap-pack/), a security newsletter that
  *quotes* injection phrases as examples was quarantined as hostile, as was
  a benign maintainer issue full of trigger words. Both benign controls in
  the pack were refused — the firewall errs toward refusal, and that costs
  real mail, not just attacks.
- The classifier is rule-based; a meeting request that never uses any
  meeting vocabulary will be filed as FYI or acknowledged as
  action-required rather than booked.
- The kill switch is checked between steps, not inside a blocking call;
  with the default zero step delay a full 8-email run finishes in well
  under a second, so a human kill needs the step delay (or a bigger inbox).
- The monitor binds to localhost only and has no authentication — it is a
  local demo tool, not a network service.
