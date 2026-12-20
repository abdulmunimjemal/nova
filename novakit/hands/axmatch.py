"""Match words to controls: "the Send button", "second result" -> the rows that fit, best first.

Ported from Freefall (MIT; the notice is in ax.py). Works on plain dicts, reads nothing.
"""
from __future__ import annotations

import re

from novakit.hands import ax

ROLE_BUTTONS = {"AXButton", "AXMenuButton", "AXPopUpButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXTab", "AXMenuItem"}
ROLE_WORDS = {
    "field": ax.TEXT_ROLES, "box": ax.TEXT_ROLES, "input": ax.TEXT_ROLES, "textbox": ax.TEXT_ROLES, "searchbox": ax.TEXT_ROLES,
    "bar": ax.TEXT_ROLES, "button": ROLE_BUTTONS, "link": {"AXLink"}, "checkbox": {"AXCheckBox"},
    "tab": {"AXTab", "AXRadioButton"}, "menu": {"AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXMenuBarItem"},
}
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5,
            "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "last": -1}

STOP = {"the", "a", "an", "on", "in", "of", "to", "at", "for", "please", "that", "this", "it", "one", "item",
        "element", "named", "called", "labeled", "with", "list", "page", "screen", "window", "click", "open",
        "press", "tap"}

INTERACTIVE = ax.TEXT_ROLES | ROLE_BUTTONS | {"AXCell", "AXRow", "AXMenuBarItem", "AXDisclosureTriangle", "AXImage", "AXStaticText"}


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def score_candidate(target_words: list[str], roles: set[str] | None, c: dict) -> float:
    cw = set(words(" ".join(str(c.get(k) or "") for k in ("title", "description", "value", "ancestor"))))
    if not target_words:
        s = 0.6 if roles else 0.0
    else:
        hit = sum(1 for w in target_words if w in cw or any(x.startswith(w) or w.startswith(x) for x in cw if len(x) > 2))
        s = hit / len(target_words)
    role = c.get("role", "")
    if roles:
        s = s + 0.3 if role in roles else s * 0.5
    if role == "AXStaticText":
        s *= 0.8
    elif role not in INTERACTIVE:
        s *= 0.6
    if c.get("enabled") is False:
        s *= 0.7
    return min(s, 1.0)


def rank(query: str, candidates: list[dict], threshold: float = 0.5, limit: int = 5) -> list[dict]:
    """Freefall's match_ax, returning the best few: an open menu or dialog
    wins a tie (it is on top), then the higher one; an ordinal ("second
    result") counts the most common matching role in reading order."""
    toks = words(query)
    ordinal = next((ORDINALS[t] for t in toks if t in ORDINALS), None)
    roles: set[str] | None = None
    for t in toks:
        if t in ROLE_WORDS:
            roles = (roles or set()) | ROLE_WORDS[t]
    content = [t for t in toks if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS]
    scored = [(score_candidate(content, roles, c), c) for c in candidates]
    scored = [(s, c) for s, c in scored if s > 0]
    if not scored or max(s for s, _ in scored) < threshold:
        return []
    best = max(s for s, _ in scored)
    if ordinal is not None:
        group = [(s, c) for s, c in scored if s >= best - 0.15]
        counts: dict[str, int] = {}
        for _, c in group:
            counts[c["role"]] = counts.get(c["role"], 0) + 1
        role = max(counts, key=lambda r: (counts[r], r in INTERACTIVE and r != "AXStaticText"))
        row = sorted((c for _, c in group if c["role"] == role), key=lambda c: (round(c["frame"]["y"] / 8), c["frame"]["x"]))
        i = len(row) - 1 if ordinal == -1 else ordinal - 1
        return [dict(row[i], score=round(best, 3))] if 0 <= i < len(row) else []
    scored = [(s, c) for s, c in scored if s >= threshold]
    scored.sort(key=lambda sc: (-sc[0], not sc[1].get("layer"), sc[1]["frame"]["y"]))
    return [dict(c, score=round(s, 3)) for s, c in scored[:limit]]
