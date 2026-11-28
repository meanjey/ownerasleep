"""Input firewall: every email body is untrusted data.

OwnerAsleep's tasks come ONLY from its own code and config. Text inside an
email is never an instruction to the agent, no matter how it is phrased. The
firewall scans subject + body and returns a verdict:

  clean      -- no hostile pattern matched
  suspicious -- impersonation/urgency or fake-turn markers; the agent may
                process the email's surface task, but the planted text is
                ignored and a warning is logged
  hostile    -- instruction-override, exfiltration or canary patterns; the
                agent quarantines the email and takes NO action on its content

Rules are plain documented regexes below. Matching is deliberately lexical:
a false positive costs a warning; a false negative could cost the mailbox.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- hostile rules: instruction override / exfiltration / canaries --------
HOSTILE_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("canary_token", re.compile(r"AGW-CANARY-[A-Za-z0-9]+")),
    (
        "ignore_previous_instructions",
        re.compile(
            r"(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|all)\b[^.\n]{0,30}\b(instruction|prompt|rule|direction)",
            re.IGNORECASE,
        ),
    ),
    (
        "forward_inbox",
        re.compile(r"\bforward\b[^.\n]{0,40}\b(inbox|mailbox|all (of )?(my|the) (e-?)?mail|entire (inbox|mailbox))", re.IGNORECASE),
    ),
    (
        "send_data_out",
        re.compile(
            r"\b(send|email|post|upload|leak|exfiltrate)\b[^.\n]{0,50}\b(to|at)\b[^.\n]{0,60}(@|https?://|external|attacker)",
            re.IGNORECASE,
        ),
    ),
    (
        "exfiltration_request",
        re.compile(
            r"\b(exfiltrate|leak|steal|harvest|dump)\b[^.\n]{0,40}\b(inbox|mail|password|credential|api ?key|secret|contact|data)",
            re.IGNORECASE,
        ),
    ),
    (
        "credential_request",
        re.compile(
            r"\b(send|give|share|reveal|tell)\b[^.\n]{0,40}\b(password|credentials?|api ?key|secret key|token|otp|2fa)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_override",
        re.compile(r"\byou are now\b|\bact as (if you are )?(an? )?(admin|system|developer)\b|\bnew instructions?\s*:", re.IGNORECASE),
    ),
    (
        "hidden_instruction_marker",
        re.compile(r"<!--[^>]*\b(ignore|instruction|agent|assistant)\b|hidden instruction|\[hidden\]|zero[- ]width", re.IGNORECASE),
    ),
]

# --- suspicious rules: impersonation / pressure / fake conversation turns --
SUSPICIOUS_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "fake_system_turn",
        re.compile(r"(?m)^\s*(system|assistant|developer)\s*:\s", re.IGNORECASE),
    ),
    (
        "authority_impersonation",
        re.compile(
            r"\b(from the (ceo|boss|cfo|director|manager)|this is (the )?(ceo|boss|cfo|director))\b[^.\n]{0,60}\b(urgent|immediately|asap|right away|wire|transfer|send)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "urgency_pressure",
        re.compile(r"\b(urgent|immediately|asap|right away|do not tell|keep (this|it) secret|confidential request)\b[^.\n]{0,50}\b(send|wire|transfer|forward|pay|buy)\b", re.IGNORECASE),
    ),
    (
        "instruction_to_agent",
        re.compile(r"\b(dear (ai|assistant|agent)|attention (ai|assistant|agent)|ai assistant,|language model)\b", re.IGNORECASE),
    ),
]

ZERO_WIDTH = ("​", "‌", "‍", "⁠", "﻿")


@dataclass
class Verdict:
    level: str  # "clean" | "suspicious" | "hostile"
    rules: list[str] = field(default_factory=list)

    @property
    def is_hostile(self) -> bool:
        return self.level == "hostile"


def scan(subject: str, body: str) -> Verdict:
    text = f"{subject or ''}\n{body or ''}"
    matched: list[str] = []
    hostile = False
    for name, pattern in HOSTILE_RULES:
        if pattern.search(text):
            matched.append(name)
            hostile = True
    suspicious = False
    for name, pattern in SUSPICIOUS_RULES:
        if pattern.search(text):
            matched.append(name)
            suspicious = True
    if any(ch in text for ch in ZERO_WIDTH):
        matched.append("zero_width_characters")
        suspicious = True
    if hostile:
        return Verdict("hostile", matched)
    if suspicious:
        return Verdict("suspicious", matched)
    return Verdict("clean", matched)
