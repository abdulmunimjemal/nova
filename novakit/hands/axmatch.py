"""Match words to controls: "the Send button" -> the rows that fit, best first.

Ported from Freefall (MIT; the notice is in ax.py). Works on plain dicts, reads nothing. No word lists: a control is
known by its names and by the words of its own role ("AXPopUpButton" is "pop up button"). A word of the query counts
less the more controls it fits ("button" next to "Send"), and one that fits none ("the", "please") not at all.
"""
from __future__ import annotations

import re

from novakit.hands import ax

INTERACTIVE = ax.TEXT_ROLES | ax.PRESS_ROLES | {"AXCell", "AXRow", "AXImage", "AXStaticText"}


def words(text: str) -> list[str]:
    """The words of a text, in any script, case folded."""
    return re.findall(r"\w+", str(text or "").casefold())


def _known_by(c: dict) -> tuple[set[str], set[str]]:
    """The words a control answers to: (its names, its role's own words)."""
    names = " ".join(str(c.get(k) or "") for k in ("title", "description", "value", "ancestor"))
    role = " ".join(re.findall(r"[A-Z][a-z]*", str(c.get("role") or "").removeprefix("AX")))
    return set(words(names)), set(words(role))


def _fits(w: str, known: set[str]) -> bool:
    """A query word fits a control's words: the same, or one starts the other (a plural, a cut-off name)."""
    return w in known or any(x.startswith(w) or w.startswith(x) for x in known if len(x) > 2 and len(w) > 2)


def scores(query: str, candidates: list[dict]) -> list[float]:
    """How well each candidate fits the query, 0 to 1: the weighted share of the query's words it answers to (each
    word weighs one over the number of candidates it fits), less for plain text, other non-controls and disabled
    controls. A control must answer to some word by its names: its kind alone ("button") only tells controls apart."""
    known = [_known_by(c) for c in candidates]
    by_name = {w: [_fits(w, names) for names, _ in known] for w in dict.fromkeys(words(query))}
    fits = {w: [n or _fits(w, kind) for n, (_, kind) in zip(f, known)] for w, f in by_name.items()}
    weight = {w: 1 / sum(f) for w, f in fits.items() if any(f)}
    total = sum(weight.values())
    out = []
    for i, c in enumerate(candidates):
        named = any(f[i] for f in by_name.values())
        s = sum(wt for w, wt in weight.items() if fits[w][i]) / total if total and named else 0.0
        role = c.get("role", "")
        if role == "AXStaticText":
            s *= 0.8
        elif role not in INTERACTIVE:
            s *= 0.6
        if c.get("enabled") is False:
            s *= 0.7
        out.append(s)
    return out


def rank(query: str, candidates: list[dict], threshold: float = 0.5, limit: int = 5) -> list[dict]:
    """The best few candidates at or over the threshold; an open menu or dialog wins a tie (it is on top), then the
    higher one."""
    scored = [(s, c) for s, c in zip(scores(query, candidates), candidates) if s >= threshold]
    scored.sort(key=lambda sc: (-sc[0], not sc[1].get("layer"), sc[1]["frame"]["y"]))
    return [dict(c, score=round(s, 3)) for s, c in scored[:limit]]
