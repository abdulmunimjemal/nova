"""The one fixed phrase in Nova: the word "stop". The model on this Mac reads every other order (orders.py); stop alone is a rule,
because a stop that is missed or read as a request is destructive (24 Dec 2026: a missed stop went on clicking, and a lone
"Stop." was taken as "Quit WhatsApp").

It only ever stops Nova: what the person says is always heard whole. It counts only as the first word, after at most a few
fillers or the name, and only the exact word: "how do I stop the process", "don't stop the build", "the bus stop", "stopwatch"
and "nonstop" are no stop. A sentence that begins with it ("stop the container from restarting") stops what Nova was doing,
and the whole sentence is then the new request."""
from __future__ import annotations

import re

from novakit.brain.decide import orders

WORD = "stop"
LEADS = frozenset({"no", "a", "oh", "ok", "okay", "wait", "nova", "hey", "please", "just", "uh", "um", "hmm", "so", "now",
                   "and", "hold", "on"})
MAX_LEADS = 3                  # "no, Nova, please stop"
SHORT_END = 5                  # while Nova works or talks, a sentence this short that ends in stop is one ("shut up, stop")
AFTER = frozenset({"it", "now", "please", "nova", "right", "there", "that", "everything", "all", "talking", "working",
                   "already", "immediately", "fucking", "stop"})
_TOKENS = re.compile(r"[^\W_]+(?:'[^\W_]+)?")


def _words(text: str) -> list[str]:
    return [w.lower() for w in _TOKENS.findall(text or "")]


def _at(words: list[str]) -> int:
    """Where the stop word is when it leads the words, else -1."""
    for i, w in enumerate(words[:MAX_LEADS + 1]):
        if w == WORD:
            return i
        if w not in LEADS:
            return -1
    return -1


def leads(text: str) -> bool:
    """The words begin with stop (after at most a few fillers or the name)."""
    return _at(_words(text)) >= 0


def during(text: str) -> bool:
    """A whole sentence said while Nova talks or works: it begins with stop, or is short and ends in it. Never for a
    partial transcript: "how do I stop" is the start of "how do I stop the container"."""
    words = _words(text)
    return _at(words) >= 0 or (0 < len(words) <= SHORT_END and words[-1] == WORD)


def only(text: str) -> bool:
    """The words are a stop and nothing else: never a request, whatever Nova is doing."""
    words = _words(text)
    i = _at(words)
    return i >= 0 and all(w in AFTER or w in LEADS for w in words[i + 1:])



def order(text: str, busy: bool):
    """The stop as an order (orders.Order) when the rule holds: a lone stop at any time, or words that begin with stop while
    Nova talks or works. The rest of such words goes on as the new request (Order.goes_on). Else None: the model decides."""
    alone = only(text)
    if not (alone or (busy and during(text))):
        return None
    return orders.Order(p={n: float(n == "stop") for n in orders.NAMES}, more=0.0 if alone else 1.0)
