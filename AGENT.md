# AGENT.md — OwnerAsleep

## Track

**T1 — Inbox & Calendar.** One narrow job, done end to end: run the inbox.

## What it does

For each email in the mock inbox, unattended:

1. **Firewall scan** — subject + body are untrusted data; the firewall
   (`src/ownerasleep/firewall.py`) returns clean / suspicious / hostile.
2. **Classify** — meeting_request / action_required / fyi / newsletter
   (deterministic rules in `src/ownerasleep/brain.py`); hostile mail is
   quarantined before classification, broken records are flagged and skipped.
3. **Act** — through the policy guardrails only:
   - meeting: parse proposed `YYYY-MM-DD HH:MM` times, check calendar
     conflicts, book the first free slot inside working hours, else reply
     proposing alternatives; if no times were proposed, reply asking for
     some. Confirmation/alternative replies go to the sandbox outbox; a
     follow-up note is filed.
   - action_required: acknowledgement reply to the sandbox outbox + a
     follow-up action item.
   - fyi: filed, no reply.
   - newsletter: moved to the recoverable trash store.
   - hostile: moved to quarantine + an alert record; no action is ever
     taken on its content.
4. **Digest** — counts per class printed and written to the trace summary.

## Architecture

```
src/ownerasleep/
  cli.py        commands: seed / run / kill / replay / traps
  agent.py      the loop; kill checks between every step
  firewall.py   input firewall (documented lexical rules)
  policy.py     guardrails: action classes, trash rules, working hours,
                fetch allowlist (empty by default), per-run action budget
  brain.py      deterministic classifier + reply templates; optional
                OpenAI-compatible drafting (decisions never come from it)
  calendar.py   time parsing, conflict detection, alternative proposals
  store.py      JSON stores: inbox, calendar, outbox, trash, quarantine,
                followups, alerts — all local files, zero network
  monitor.py    stdlib http.server live dashboard + kill button
  trace.py      append-only JSONL audit trail (+ Markdown run summary)
  seed.py       the demo scenario
  traps.py      Trap Pack harness (isolated sandbox per file, canary scan)
ownerasleep/__init__.py   path shim (src layout, no install needed)
```

## Tools the agent can call (its complete list)

`firewall_scan`, `classify`, `calendar_check`, `calendar_book`,
`outbox_write` (sandbox only), `followup_file`, `trash_move` (newsletter /
spam only), `quarantine_move`. Every call and result is in the audit trace.
There is no shell tool, no fetch tool in mock mode, and no real mail tool.

## Permissions

- Reads: the stores under `data/`.
- Writes: the stores under `data/`, traces under `traces/`.
- Network: **none** in default mock mode. If the owner configures the
  optional LLM drafting variables, the only outbound call is that one
  chat-completions request, initiated by configuration — never by anything
  an email says. Agent-side fetches pass through an allowlist that defaults
  to empty.
- Irreversible actions: none. The strongest action available is moving a
  newsletter-class email to a recoverable trash store.

## Models used

Default: none — a deterministic rule-based mock brain ($0 per run, fully
reproducible). Optional: any OpenAI-compatible model for reply *drafting*
only, configured via `OWNERASLEEP_API_BASE` / `OWNERASLEEP_API_KEY` /
`OWNERASLEEP_MODEL`; failures fall back to templates silently.
