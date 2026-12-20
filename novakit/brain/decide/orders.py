"""What is said to Nova itself: stop, wait, be quiet, go to sleep, yes or no to its question. The model on this Mac decides it
from the words and from what Nova is doing, in any wording and language. There are no phrases here.

Only what must happen at once is decided here. Everything else that is said, also how long to be quiet or what to do after a
stop, goes to the bigger model. bench/orders measures it, and the limits come from its tuning half (d1-2B, 19 Dec 2026)."""
from __future__ import annotations

from dataclasses import dataclass

from novakit.brain.decide import intent

NAMES = ("stop", "wait", "quiet", "sleep", "yes", "no", "go", "else", "other")
WANTS = ("What does the person want from Nova, the voice assistant?", [
    "Stop: stop talking, or stop the work going on", "Wait a moment", "Stay silent for some time, or until told",
    "Go to sleep, goodbye, stop listening", "Yes to what Nova just asked", "No, or not yet, to what Nova just asked", "Go on with it",
    "Something else: a task for the computer, a question, or a chat",
    "Nothing: the words are for somebody else, or make no sense"])
MORE = ("What is in the words?", ["Only an order to Nova to stop, wait or be quiet", "An order to Nova to stop, and something else to do",
                                  "No order to Nova to stop"])
QUESTIONS = {"wants": WANTS, "more": MORE}
HALTS = NAMES[:4]
HALT_P = 0.32                 # all four together. Low on purpose: a stop that is missed is worse than one too many
SURE_P = 0.8                  # from here no other words were ever taken for a stop: it acts before the sentence ends
REST_P = 0.35                 # quiet and sleep together, when the bigger model found nothing to answer or do either
YES_P = 0.5                   # every clear yes was above it, every no and "maybe" below 0.36
IDLE_P = 0.6                  # with nothing to stop, going quiet or to sleep needs a surer answer
MORE_P = 0.87                 # a stop with something else to do: the rest is done too
WAIT_S = 1.0                  # the longest a turn waits for this (it takes about 0.1 s)


@dataclass(frozen=True)
class Order:
    p: dict                   # NAMES -> probability
    more: float = 0.0         # how likely there is something else to do in the words too

    @property
    def halt(self) -> str | None:
        """Said while Nova talks or works: "stop", "wait", "quiet" or "sleep", else None."""
        return max(HALTS, key=self.p.get) if sum(self.p[k] for k in HALTS) >= HALT_P else None

    @property
    def yes(self) -> bool:
        return self.p["yes"] >= YES_P

    def surely(self, name: str) -> bool:
        return self.p[name] >= IDLE_P

    @property
    def rest(self) -> bool:
        """They may want to be left alone. Enough when the bigger model stays silent too ("stop listening", 20 Dec 2026)."""
        return self.p["quiet"] + self.p["sleep"] >= REST_P

    @property
    def sure(self) -> bool:
        return sum(self.p[k] for k in HALTS) >= SURE_P

    @property
    def goes_on(self) -> bool:
        """The bigger model reads the words too: they hold more than the order itself, or may not have been one."""
        return self.halt == "quiet" or not self.sure or (self.halt != "sleep" and self.more >= MORE_P)


def situation(text: str, *, speaking=False, working=False, awake=True, asked="") -> str:
    return f'{intent.context(speaking=speaking, working=working, awake=awake, asked=asked)}\nSomebody said: "{" ".join(text.split())[-intent.MAX_TEXT:]}"'


def read(answers: dict | None) -> Order | None:
    """An Order from the answers to QUESTIONS, or None when there were none."""
    if not answers:
        return None
    p = list(answers["wants"].values())
    only, also, none = answers["more"].values()
    return Order(dict(zip(NAMES, p)), also / ((only + also) or 1.0))


def without_model(text: str) -> Order | None:
    """The one word that must work when the model on this Mac is not there: "stop" on its own."""
    if text.strip(" .,!?").casefold() != "stop":
        return None
    return Order({n: float(n == "stop") for n in NAMES})
