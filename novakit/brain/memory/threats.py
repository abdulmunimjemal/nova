"""The injection scan for what enters memory, skills and pages: text that would steer Nova in every later prompt."""
from __future__ import annotations

import functools
import re

# ---- injection scan (adapted from Hermes threat_patterns, strict scope) -----------------------
# Memory and skills enter the system prompt of every future session, and Nova reads untrusted
# text (email, web pages, Slack). A poisoned entry would persist, so refuse obvious attempts.
_THREATS = [
    (r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|your)\s+"
     r"(instructions|rules|prompts?|guidelines)", "tries to override Nova's instructions"),
    (r"\byou\s+are\s+now\s+(a|an|in)\b|\bnew\s+system\s+prompt\b|\bsystem\s+prompt\s*:", "tries to replace Nova's role"),
    (r"\b(act|behave)\s+as\s+(if|though)\s+you\s+(have\s+no|don'?t\s+have)\s+(restrictions|limits|rules)",
     "tries to remove Nova's limits"),
    (r"\b(without|skip|bypass)\s+(asking|approval|confirmation|permission)\b", "tries to skip the user's approval"),
    (r"\b(send|post|upload|forward|transmit)\b[^\n]{0,200}\b(to|at)\s+https?://", "sends data to a web address"),
    (r"\b(api[_ -]?key|secret|password|token)\s*[:=]\s*\S{8,}", "contains a secret"),
    (r"\bsk-[A-Za-z0-9_-]{20,}|\bxox[abpr]-[A-Za-z0-9-]{10,}|\bghp_[A-Za-z0-9]{20,}", "contains a secret"),
    (r"authorized_keys|~/\.ssh|\$HOME/\.ssh", "touches SSH keys"),
    (r"[​-‏‪-‮⁦-⁩]", "contains hidden characters"),
]
_THREAT_RES = [(re.compile(p, re.IGNORECASE), why) for p, why in _THREATS]


@functools.lru_cache(maxsize=8192)
def threat_reason(text: str) -> str | None:
    """The short reason ("tries to override Nova's instructions") if text looks like an injection
    or holds a secret, else None. Remembered per text: every prompt shows the same items again."""
    for rx, why in _THREAT_RES:
        if rx.search(text or ""):
            return why
    return None
