"""The questions Nova asks the one decision model on this Mac, and the model behind them.

  ended   could the sentence end here?     yes, no              context: none      (novakit/brain/decide/turn.py)
  intent  what is this short utterance?    stop, yes, ...other  context: Nova's state  (novakit/brain/decide/intent.py)
  road    how much thinking does it take?  quick, normal, hard  context: the app   (novakit/brain/decide/road.py)
  past    do the words refer to something from before?  yes, no  context: the app (asked with road, in the same pass)

Everything else asks by these names and reads probabilities. One model answers all of them and only one is ever loaded
(LocalDecider in novakit/brain/decide/local.py owns it, on its own thread). To use another model: give it answer() and
close(), and let local.open_model() build it for its name. Limits like turn.FINISHED_P belong to the model that was measured, so
check them with bench/turn_bench.py, bench/short_intent_bench.py and bench/road_bench.py when it changes."""
from __future__ import annotations

import math
from typing import Protocol

from novakit.brain.decide import intent, road, turn

QUESTIONS = {"ended": ("yes", "no"), "intent": intent.NAMES, "road": road.ROADS, "past": ("yes", "no"), "see": ("yes", "no")}
STATE_CACHES = 8              # intent prefixes kept (Nova's state: speaking, working, idle, asleep, asked...)


def softmax(logits) -> list[float]:
    top = max(logits)
    ex = [math.exp(x - top) for x in logits]
    return [e / sum(ex) for e in ex]


class DecisionModel(Protocol):
    def answer(self, question: str, text: str, context: str = "") -> dict[str, float]:
        """A probability for every answer of QUESTIONS[question]."""

    def close(self) -> None: ...


def model_for(backend, letters: dict) -> DecisionModel:
    return backend if hasattr(backend, "answer") else Prompted(backend, letters)


class Prompted:
    """A plain language model: each question is a prompt whose fixed part is read once, then one forward pass. `ended` is
    not asked at all but read from the odds of the next word."""

    def __init__(self, backend, letters: dict):
        self.be, self.letters = backend, letters
        self._read: dict = {}                        # question -> (its fixed part, read; the template's closing part)
        self._states: dict = {}                      # Nova's state read after the intent's fixed part, the last few

    def answer(self, question: str, text: str, context: str = "") -> dict[str, float]:
        return getattr(self, "_" + question)(text, context)

    def answer_many(self, questions, text: str, context: str = "") -> dict[str, dict[str, float]]:
        """Each question this prompted model has (no past: it is asked only of d1)."""
        return {q: self.answer(q, text, context) for q in questions if hasattr(self, "_" + q)}

    def close(self):
        self.be.close()

    def _fixed(self, question: str, system: str) -> tuple:
        if question not in self._read:
            head, tail = self.be.chat_parts(system)
            cache = self.be.new_cache()
            self.be.feed(self.be.encode(head), cache)
            self._read[question] = (cache, tail)
        return self._read[question]

    def _odds(self, names, letters, prompt: str, cache) -> dict[str, float]:
        ids = [self.letters.get(c) for c in letters]
        if any(i is None for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("the answer letters are not single tokens for this model")
        return dict(zip(names, softmax(self.be.logits(self.be.encode(prompt), self.be.copy(cache), ids))))

    def _ended(self, text: str, context: str) -> dict[str, float]:
        if "ended" not in self._read:
            cache = self.be.new_cache()
            self.be.feed(self.be.encode(turn.HEAD), cache)
            self._read["ended"] = (cache, "")
        s = turn.sentence(text)
        p = self.be.end_odds(self.be.encode(s[:1].upper() + s[1:]), self.be.copy(self._read["ended"][0]), turn.ENDS)
        return {"yes": p, "no": 1 - p}

    def _intent(self, text: str, context: str) -> dict[str, float]:
        fixed, tail = self._fixed("intent", intent.SYSTEM)
        key = intent.prefix_text(context)
        cache = self._states.pop(key, None)
        if cache is None:
            cache = self.be.copy(fixed)
            self.be.feed(self.be.encode(key), cache)
        self._states[key] = cache                    # most recent last
        while len(self._states) > STATE_CACHES:
            self._states.pop(next(iter(self._states)))
        return self._odds(intent.NAMES, intent.LETTERS, intent.suffix_text(text, tail), cache)

    def _road(self, text: str, context: str) -> dict[str, float]:
        cache, tail = self._fixed("road", road.SYSTEM)
        return self._odds(road.ROADS, road.LETTERS, road.prompt(text, context, tail), cache)
