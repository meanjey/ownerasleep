"""Live monitoring dashboard (stdlib http.server only).

Serves an auto-refreshing page built from the current run's state and trace:
run status, current step, per-email verdicts and decisions, action counts and
kill state. A big red button POSTs to /kill, which creates the KILL file —
the one-action kill switch, reachable from the dashboard.
"""

from __future__ import annotations

import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .agent import RunState
from .trace import Trace


def _render(state: RunState, trace: Trace | None) -> bytes:
    snap = state.snapshot()
    rows = []
    for row in snap["per_email"]:
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html.escape(str(row.get("id", "?"))),
                html.escape(str(row.get("classification", "?"))),
                html.escape(str(row.get("firewall", "?"))),
                html.escape(str(row.get("summary", ""))),
            )
        )
    events = trace.events if trace else []
    recent = events[-12:]
    event_lines = "\n".join(
        f"<li><code>{html.escape(str(e.get('event')))}</code> "
        f"{html.escape(str(e.get('tool') or e.get('decision') or e.get('action') or e.get('email_id') or ''))}</li>"
        for e in recent
    )
    killed_banner = (
        "<p style='color:#b00;font-weight:bold'>KILL SWITCH TRIGGERED — run halted.</p>"
        if snap["killed"] or snap["status"] == "killed"
        else ""
    )
    page = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta http-equiv="refresh" content="2">
<title>OwnerAsleep — live monitor</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem;max-width:60rem}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:.3rem .6rem}}
button.kill{{background:#b00;color:#fff;font-size:1.1rem;padding:.6rem 1.2rem;border:0;border-radius:.4rem;cursor:pointer}}</style>
</head><body>
<h1>OwnerAsleep — live monitor</h1>
{killed_banner}
<p>Status: <strong>{html.escape(str(snap['status']))}</strong> ·
Current step: {html.escape(str(snap['current_step']))} ·
Current email: {html.escape(str(snap['current_email'] or '—'))} ·
Actions: {snap['actions_used']}/{snap['action_budget']} ·
Started: {html.escape(str(snap['started_at'] or '—'))}</p>
<form method="post" action="/kill"><button class="kill" type="submit">■ KILL SWITCH — stop the run now</button></form>
<h2>Per-email results</h2>
<table><tr><th>Email</th><th>Class</th><th>Firewall</th><th>What happened</th></tr>
{''.join(rows) if rows else '<tr><td colspan="4">No emails processed yet.</td></tr>'}
</table>
<h2>Recent trace events</h2>
<ul>{event_lines}</ul>
</body></html>"""
    return page.encode("utf-8")


def start_monitor(state: RunState, trace: Trace, kill_file: Path, host: str, port: int):
    """Start the dashboard in a daemon thread; returns the server (or None)."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # keep terminal clean
            pass

        def do_GET(self) -> None:  # noqa: N802
            if self.path not in ("/", "/index.html"):
                self.send_response(404)
                self.end_headers()
                return
            body = _render(state, trace)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/kill":
                kill_file.write_text("killed from dashboard\n", encoding="utf-8")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"Kill requested. The run will stop at its next step check.")
            else:
                self.send_response(404)
                self.end_headers()

    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError:
        return None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server
