"""The part of an unfinished sentence that can begin, and what is left of the sentence at its end.

Which part is complete is not decided here: cuts() only lists the places where the words so far could be cut, longest
first, and the local model says where the sentence could have ended (novakit/app/ahead.py). No word lists."""

import difflib
import re

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
_LEAD = re.compile(r"^[\s,.;:!?]+")
MIN_WORDS, MAX_CUTS = 2, 8


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text or "")]


def cuts(text: str, after: int = 0) -> list[str]:
    """The words so far, cut at each of the last MAX_CUTS words, longest first. `after`: words already begun."""
    marks = list(_WORD.finditer(text or ""))
    least = max(MIN_WORDS, after + 1)
    return [text[:marks[n - 1].end()].strip() for n in range(len(marks), least - 1, -1)][:MAX_CUTS]


def _align(full: str, begun: str) -> tuple[list, list, int]:
    """(words of `begun`, places of the first words of `full`, how many of them `begun` covers; 0 when `full` does
    not start that way). Words heard a little differently at the end ("mail" for "email") count as the same here."""
    want, marks = words(begun), list(_WORD.finditer(full or ""))
    got = []
    for m in marks[:len(want) + 2]:
        near = difflib.get_close_matches(m.group(0).lower(), want, n=1, cutoff=0.75)
        got.append(near[0] if near else m.group(0).lower())
    best, cut = 0.0, 0
    for n in range(max(1, len(want) - 2), len(got) + 1):
        r = difflib.SequenceMatcher(None, want, got[:n], autojunk=False).ratio()
        r += 0.01 * (got[n - 1] == want[-1])                  # equal scores: end on the same last word
        if r > best:
            best, cut = r, n
    return want, marks, cut if best >= 0.75 else 0


def changed(full: str, begun: str) -> bool:
    """A word that was begun is not in the final hearing of that part ("jazz" became "rock", "Ken" became "Kenya")."""
    want, marks, cut = _align(full, begun)
    return bool(cut) and bool(set(want) - {m.group(0).lower() for m in marks[:cut]})


def remainder(full: str, begun: str) -> str | None:
    """What `full` says after `begun`, its start as heard earlier (a word or two may have been heard differently):
    "" when nothing is left, None when `full` does not start that way."""
    if not words(begun):
        return full
    _, marks, cut = _align(full, begun)
    return _LEAD.sub("", full[marks[cut - 1].end():]).strip() if cut else None
