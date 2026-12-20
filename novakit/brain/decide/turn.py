"""Has the user finished, or are they only pausing? Read from the local model, not asked.

At a short silence the sentence so far is put after a few finished sentences, and the model's own next-word odds say
how likely a sentence is to end right there: "open Safari" may end, "what's the weather in" may not. Asking the same
model "finished or not?" was far worse (it leaned to one answer); bench/turn_bench.py measures both kinds of mistake.
d1 answers from a list instead (d1.py). Measured with it on 19 Dec 2026 on sentences not used to choose the limits: 22 of
25 finished ones end early, 0 of 25 pauses are cut off, 42 ms.

The answer only moves the silence that ends a turn: shorter when finished, longer when not, unchanged when unsure,
late or switched off."""

import re

HEAD = ("Things people say to their voice assistant, each one complete:\n"
        '"Open Safari."\n"Who won the match last night?"\n"Not that one, the other one."\n'
        '"Remind me to water the plants tomorrow at nine."\n"Thanks, that\'s great."\n"')
ENDS = re.compile(r"^\s*[.?!\"\u201d\n]")       # a next token that closes the sentence
COULD_END_P = 0.5                                 # an early transcript that could be the whole sentence
FINISHED_P, GOING_ON_P = 0.64, 0.28              # d1-2B's, from the first set of bench/turn_bench.py
FINISHED_MS, GOING_ON_MS = 320, 1200
WAIT_S = 0.15                                    # the longest the early transcript waits for the answer
MODES = ("model", "silence")


def sentence(text: str) -> str:
    """The words without the full stop speech to text puts after any pause."""
    return " ".join((text or "").split())[-300:].rstrip(" .,;:!?\u2026")


def silence_ms(p: float | None, normal_ms: float) -> float:
    """The silence that ends this turn. A user's own longer or shorter setting keeps its meaning."""
    if p is None:
        return normal_ms
    if p >= FINISHED_P:
        return min(normal_ms, FINISHED_MS)
    return max(normal_ms, GOING_ON_MS) if p <= GOING_ON_P else normal_ms
