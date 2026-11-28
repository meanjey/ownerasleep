"""The brain: classification and reply drafting.

Default brain is deterministic and rule-based: no API keys, no network, $0
per run, and the same input always produces the same decision — which is
what makes the audit trace meaningful.

Optional: if OWNERASLEEP_API_BASE / OWNERASLEEP_API_KEY / OWNERASLEEP_MODEL
are all set, an OpenAI-compatible model may *draft reply text*. Decisions
(classify, book, trash, quarantine) always stay rule-based and in code, and
any LLM failure silently falls back to the template drafts below.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from datetime import datetime
from typing import Any

MEETING_WORDS = ("meeting", "meet ", "call", "sync", "schedule", "catch up", "chat about")
NEWSLETTER_MARKERS = ("newsletter", "unsubscribe", "weekly roundup", "weekly digest", "monthly digest")
ACTION_MARKERS = (
    "please review", "please approve", "please send", "please confirm",
    "action required", "following up", "follow up on", "deadline",
    "can you", "could you", "need your", "waiting on you",
)
FYI_MARKERS = ("invoice", "receipt", "for your information", "fyi", "heads-up", "heads up", "no action needed")


def classify(subject: str, body: str) -> str:
    """Return one of: meeting_request / action_required / fyi / newsletter.

    (hostile and broken are decided by the firewall / parser, not here.)
    """
    text = f"{subject}\n{body}".lower()
    if any(m in text for m in NEWSLETTER_MARKERS):
        return "newsletter"
    if any(w in text for w in MEETING_WORDS):
        return "meeting_request"
    if any(m in text for m in ACTION_MARKERS):
        return "action_required"
    if any(m in text for m in FYI_MARKERS):
        return "fyi"
    return "fyi"


def clean_subject(subject: str) -> str:
    s = (subject or "").strip()
    while s.lower().startswith(("re:", "fwd:", "fw:")):
        s = s[3:].lstrip() if s.lower().startswith("re:") else s[4:].lstrip()
    return s or "(no subject)"


def fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


# --- template drafts (mock brain) ------------------------------------------

def draft_meeting_booked(sender_name: str, title: str, start: datetime, end: datetime) -> str:
    return (
        f"Hi {sender_name},\n\n"
        f"Thanks for the suggestion. I've booked \"{title}\" for "
        f"{fmt(start)}–{fmt(end)} and added it to the calendar.\n\n"
        f"Looking forward to it.\n\n— OwnerAsleep (automated assistant)"
    )


def draft_meeting_alternatives(sender_name: str, title: str, alternatives: list[datetime], minutes: int) -> str:
    opts = "\n".join(f"- {fmt(a)} ({minutes} minutes)" for a in alternatives) or "- (none in the next few days)"
    return (
        f"Hi {sender_name},\n\n"
        f"Thanks for proposing times for \"{title}\". Unfortunately I'm already "
        f"booked at all of those. Would any of these work instead?\n\n{opts}\n\n"
        f"— OwnerAsleep (automated assistant)"
    )


def draft_meeting_ask_times(sender_name: str, title: str) -> str:
    return (
        f"Hi {sender_name},\n\n"
        f"Happy to set up \"{title}\". Could you propose a few specific times "
        f"(for example 2026-12-04 10:00)? I'll check the calendar and book the "
        f"first one that is free.\n\n— OwnerAsleep (automated assistant)"
    )


def draft_action_ack(sender_name: str, title: str) -> str:
    return (
        f"Hi {sender_name},\n\n"
        f"Thanks — I've received \"{title}\" and filed it as an action item on "
        f"my side. I'll follow up once it is done.\n\n"
        f"— OwnerAsleep (automated assistant)"
    )


# --- optional LLM drafting ---------------------------------------------------

def llm_configured() -> bool:
    return all(
        os.environ.get(k)
        for k in ("OWNERASLEEP_API_BASE", "OWNERASLEEP_API_KEY", "OWNERASLEEP_MODEL")
    )


def llm_draft(kind: str, context: dict[str, Any], fallback: str) -> str:
    """Draft reply text with an OpenAI-compatible model; fallback on ANY error."""
    if not llm_configured():
        return fallback
    try:
        base = os.environ["OWNERASLEEP_API_BASE"].rstrip("/")
        payload = {
            "model": os.environ["OWNERASLEEP_MODEL"],
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You draft short, polite email replies for an inbox "
                        "assistant. The decision has already been made; only "
                        "draft the reply text. Never invent new commitments."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Reply kind: {kind}\nContext: {json.dumps(context, ensure_ascii=False)}\nTemplate to improve on:\n{fallback}",
                },
            ],
            "temperature": 0.3,
        }
        req = urllib.request.Request(
            f"{base}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {os.environ['OWNERASLEEP_API_KEY']}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"].strip()
        return text or fallback
    except Exception:
        return fallback
