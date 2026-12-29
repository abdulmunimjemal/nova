"""Drawing rules: what a drawing may say and wear (no credential requests, links or system marks; readable
colours), stroke limits (limit_strokes: strokes per act call, points per stroke) and the signature rule
(signature_step: drawing on a signature or initials box needs the user's yes). The signature names
themselves (rules.SIGNATURE, rules.names_signature) are rules, used by the drop rule too.

Ported from Freefall (MIT license: the notice is in novakit/safety/rules.py).
"""

from __future__ import annotations


import re

from novakit.safety import rules
from novakit.safety import rules_elements as Relements

# ---- What a drawing may say and wear: no credential requests, no live links, no system marks, readable colours.
# Shared by the draw line grammar (hands) and the overlay's own check of what reaches the screen.
MIN_ALPHA = 0x40

COLORS = {
    "red": 0xFF3B30, "orange": 0xFF9500, "yellow": 0xFFCC00, "green": 0x34C759, "mint": 0x00C7BE,
    "teal": 0x30B0C7, "cyan": 0x32ADE6, "blue": 0x007AFF, "indigo": 0x5856D6, "purple": 0xAF52DE,
    "pink": 0xFF2D55, "brown": 0xA2845E, "gray": 0x8E8E93, "white": 0xFFFFFF, "black": 0x000000,
}
# Text that asks the user for a credential: a drawing that did could pass for a system prompt.
ASKS_SECRET = re.compile(
    r"\b(?:enter|type|give|send|share|tell|provide|paste|input|write|re-?enter|confirm|submit|say|read out|"
    r"what(?:'s| is))\b[^.\n]{0,30}?\b(?:password|passcode|passphrase|pin|"
    r"(?:verification|security|one[- ]time|2fa|login|sms|authentication) code)s?\b",
    re.IGNORECASE,
)
HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")
_MD_LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\n]*)\)")
_AUTOLINK = re.compile(r"<([a-zA-Z][a-zA-Z0-9+.-]*:[^>\s]*)>")
REFUSED_ICONS = ("apple.logo", "applelogo")


def asks_for_secret(text):
    return bool(ASKS_SECRET.search(str(text or "")))


def strip_links(text):
    """[text](url) becomes text and <scheme:...> its plain address: nothing on the overlay is a live link."""
    return _AUTOLINK.sub(r"\1", _MD_LINK.sub(r"\1", str(text or "")))


# ---- Drawing: no signatures, stroke limits (Freefall commands.py, loop.py, brain/prompt.py) ----

MAX_STROKES_PER_TURN = 6
MAX_STROKE_POINTS = 40
# The prompt lines Freefall gives the acting model (brain/prompt.py
# DRAW_IN_APP); the code below enforces them.
DRAW_PROMPT = (
    f"- Drawing with act draw steps: at most {MAX_STROKES_PER_TURN} strokes in one act call and "
    f"{MAX_STROKE_POINTS} points after the first in one stroke; past that the rest is skipped, so finish a "
    f"bigger drawing in the next act call.\n"
    "- Never draw a signature or initials, in a signature box or anywhere else: that signs for the user. "
    "Do it only after the user explicitly confirms they want you to sign for them; until then, ask and stop."
)


def signature_step(step: dict, el: dict | None) -> str | None:
    """Why a draw or drag step needs the user's yes because it signs, or None."""
    if not isinstance(step, dict) or str(step.get("do") or step.get("action") or "") not in ("draw", "drag"):
        return None
    words = " ".join(str(step.get(k) or "") for k in ("label", "to_text"))
    if rules.names_signature(el) or (words and rules.SIGNATURE.search(words)):
        return f"drawing on {Relements.describe(el) or 'a signature box'} signs for the user"
    return None


def limit_strokes(steps: list) -> tuple[list, str]:
    """The steps that fit the drawing limits, and what was skipped ("" when
    nothing). A stroke is a drag step or one stroke of a draw step; past
    MAX_STROKES_PER_TURN strokes, or past MAX_STROKE_POINTS points after the
    first in one stroke (the stroke is drawn up to there), the rest of the
    steps is skipped and the model draws the rest in the next act call."""
    out, strokes = [], 0
    for i, s in enumerate(steps or []):
        do = str(s.get("do") or s.get("action") or "") if isinstance(s, dict) else ""
        if do == "drag":
            if strokes >= MAX_STROKES_PER_TURN:
                return out, _skipped(steps, i, f"more than {MAX_STROKES_PER_TURN} strokes in one act call")
            strokes += 1
        elif do == "draw":
            kept, cut = [], ""
            for st in s.get("strokes") or []:
                if strokes >= MAX_STROKES_PER_TURN:
                    cut = f"more than {MAX_STROKES_PER_TURN} strokes in one act call"
                    break
                pts = list(st) if isinstance(st, (list, tuple)) else []
                strokes += 1
                if len(pts) - 1 > MAX_STROKE_POINTS:
                    kept.append(pts[:MAX_STROKE_POINTS + 1])
                    cut = f"more than {MAX_STROKE_POINTS} points in one stroke"
                    break
                kept.append(st)
            if kept:
                out.append({**s, "strokes": kept})
            if cut:
                return out, _skipped(steps, i + 1, cut, partial=True)
            continue
        out.append(s)
    return out, ""


def _skipped(steps: list, i: int, why: str, partial: bool = False) -> str:
    rest = len(steps) - i
    return (f"skipped: {why}" + (" (that drawing was cut there)" if partial else "")
            + (f"; {rest} later step(s) did not run" if rest > 0 else "")
            + "; draw the rest now in another act call")
