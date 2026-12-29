"""Replays made-up calls (bench/meeting_cases.py) through the meeting help and counts what it did.

    .venv/bin/python -m bench.meeting_bench tune       the calls to choose wording and limits on
    .venv/bin/python -m bench.meeting_bench test       the same eight kinds again
    .venv/bin/python -m bench.meeting_bench fresh      calls no wording was chosen on
    .venv/bin/python -m bench.meeting_bench press      from a press to the first word, all the calls as one long one
    add local to ask the decision model on this Mac first, -v to see each card

Real models, made-up time: a clock that jumps from turn to turn and runs normally while a model works. Reports asks to the
user that got no card, needless cards per hour, speed and money. A run costs a few cents.

The version before this one (a look every 15 s, 19 Dec 2026), any card near the ask counted: tune 4 of 12 asks, 40 needless
an hour, half under 7.6 s; test 7 of 12, 53 an hour, half under 6.1 s.

19 Dec 2026, late: test, when it was still unseen, 12 of 12 asks but 34 needless an hour, six of the seven where the others asked
each other: the judge was told what Sam needs and took their questions for Sam's, and did not know who was speaking. Since it
names the one who is asked and reads which voice said what: fresh (without the local model) 7 of 7, none needless in 5
minutes, half under 1.6 s. A press: half under 0.9 s, nine in ten under 1.1 s.

20 Dec 2026, what was gathered before the call in the prompt: test local 11 of 12, 5 needless an hour (1), half under 1.9 s. The
missed one names nobody and follows words of person 2; asked ten times, the judge gave it to Sam six times. A press: half under
0.6 s, nine in ten under 0.7 s, the same with 12,000 characters gathered as with nothing."""
from __future__ import annotations

import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from bench.benchlib import pct
from bench.meeting_cases import FRESH, TEST, TUNE
from novakit.assistant.meeting.model import Model
from novakit.assistant.meeting.session import Meetings, Parts
from novakit.brain import think
from novakit.brain.decide import local as local_decider
from novakit.brain.decide.decide import DEFAULT_MODEL
from novakit.brain.keyring import KeyRing
from novakit.core import paths
from novakit.core.store import Store
from novakit.settings import Settings

FINE = ("all", "term", "number", "part")          # a card here is neither missed nor needless
HEARD_S = 0.6                                     # 0.5 s of quiet ends a piece, and 0.1 s to read it


@dataclass
class Turn:
    who: str
    text: str
    label: str
    t0: float
    t1: float
    voice: int = 0


@dataclass
class Result:
    hits: dict = field(default_factory=dict)      # turn index -> seconds from the end of the ask to the card
    extra: list = field(default_factory=list)     # (turn, card) that nobody needed
    cards: int = 0


def turns(script: str) -> list[Turn]:
    """The script with times: about 2.6 words a second (5 characters without spaces), 3 s before Sam answers an ask."""
    out, t = [], 1.0
    for row in script.strip().splitlines():
        body, _, label = row.partition("  #")
        who, text = body.split(": ", 1)
        voice, who = int(who[4:] or 1) if who.startswith("them") else 0, who[:4] if who.startswith("them") else who
        if out and who == "me" and out[-1].label == "user":
            t += 3.0
        words = len(text.split())
        length = max(1.0, (words / 2.6) if words > 2 or text.isascii() else len(text) / 5)
        start = out[-1].t0 + 0.2 if who == "echo" else t
        out.append(Turn(who, text, label.strip(), start, start + length, voice))
        t = max(t, start + length) + 0.8
    return out


class Clock:
    """Made-up time that runs by itself and can jump forward."""

    def __init__(self):
        self.at, self.since = 1_790_000_000.0, time.perf_counter()

    def __call__(self) -> float:
        return self.at + time.perf_counter() - self.since

    def jump(self, t: float) -> None:
        self.at, self.since = max(t, self()), time.perf_counter()


def nova_model():
    """(a maker of Model, its names): provider, key and both models as Nova has them in its settings, from a copy of the file."""
    with tempfile.TemporaryDirectory() as d:
        copy = Path(d) / "settings.json"
        if (paths.DATA / "settings.json").exists():
            shutil.copy(paths.DATA / "settings.json", copy)
        settings = Settings(copy)
        ring = KeyRing(None, settings)
        brain, cfg = SimpleNamespace(keys=ring, settings=settings), settings.get()
        fast, smart, client = think.model_for(brain, cfg["fast_model"]["model"] or DEFAULT_MODEL), think.smart_model(brain), ring.client
    return lambda: Model(lambda: client, lambda: ring.vendor, lambda: fast, lambda: smart), f"{ring.vendor}: {fast}, {smart}"


class NoAudio:
    def __init__(self, *_, **__):
        pass

    def start(self):
        return True

    def stop(self):
        pass

    def open_piece(self):
        return None


def play(title: str, script: str, new_model, choose, show: bool) -> tuple[Result, Model]:
    clock, res, lines = Clock(), Result(), turns(script)
    model = new_model()
    with tempfile.TemporaryDirectory() as d:
        ms = Meetings(Parts(settings={"meetings": {"assist": "always", "auto_help": "few"}}, clock=clock, audio=NoAudio,
                            store=Store(Path(d) / "nova.db").meetings, model=lambda: model, transcribe=lambda a: "",
                            user=lambda: "Sam", choose=choose, voiceprint=lambda voice: np.eye(8)[voice], log=print))
        ms.call_started("zoom.us")
        m, zero, first = ms.m, clock(), {}
        m.know(title=title)
        real = m.p.publish

        def publish(kind, data):
            if kind == "meeting.card" and data["text"] and data["id"] not in first:
                first[data["id"]] = clock()
            real(kind, data)
        m.p.publish, seen = publish, 0
        m.wait_idle()
        for i, ln in enumerate(lines + [None]):
            stop = (ln.t0 if ln else lines[-1].t1 + 6) + zero
            while True:                                        # the quiet before this turn, in half seconds
                m.tick()
                m.wait_idle()
                if clock() + 0.5 >= stop:
                    break
                clock.jump(clock() + 0.5)
            cards = list(m.answers.cards.values())
            for c in cards[seen:]:
                res.cards += 1
                at = next((j for j in range(i - 1, -1, -1) if c["lines"] and lines[j].text == m.lines[c["lines"][-1] - 1]["text"]), i - 1)
                asks = [j for j in (at, at - 1) if j >= 0 and lines[j].label == "user" and j not in res.hits]
                if c["kind"] == "say" and asks:
                    res.hits[asks[0]] = first.get(c["id"], clock()) - zero - lines[asks[0]].t1
                elif not (lines[at].label in FINE or lines[at].label == "user"):
                    res.extra.append((at, f"{c['kind']}: {c['question']}"))
                if show:
                    print(f"   [{lines[at].label or '-':6}] {lines[at].text}\n        {c['kind']}: {c['question']} -> {c['text']}")
            seen = len(cards)
            if ln is None:
                break
            clock.jump(zero + ln.t1 + (HEARD_S if ln.who == "them" else 0.1))
            if ln.who == "them":
                m.hearing.others(ln.text, zero + ln.t0, zero + ln.t1, ln.voice)
            else:
                m.said(ln.text, zero + ln.t0, zero + ln.t1, "other" if ln.who == "room" else None)
        wrong = [x["text"] for x in m.lines if x["channel"] == "me" and x["text"] not in [t.text for t in lines if t.who == "me"]]
        if wrong:
            print("     not the user's words:", *wrong, sep="\n       ")
        ms.m = None
    return res, model


def press(new_model) -> None:
    """Three presses after each call, in one meeting that grows to half an hour."""
    model, waits, n = new_model(), {}, 0
    with tempfile.TemporaryDirectory() as d:
        ms = Meetings(Parts(settings={"meetings": {"assist": "always", "auto_help": "off"}}, audio=NoAudio, log=print, user=lambda: "Sam",
                            store=Store(Path(d) / "nova.db").meetings, model=lambda: model, transcribe=lambda a: ""))
        ms.call_started("zoom.us")
        m = ms.m
        m.wait_idle()
        for _, script in [*TUNE.values(), *TEST.values()]:
            for ln in turns(script):
                if ln.who in ("me", "them"):
                    m.line(ln.who, ln.text, m.started + n * 4, m.started + n * 4 + 3)
                    n += 1
            for kind in ("say", "explain", "catch_up"):
                t = time.time()
                card = m.answers.start(kind, "press")
                m.wait_idle()
                if first := m.answers._jobs[card["id"]]["first"]:
                    waits.setdefault(kind, []).append(first - t)
                else:
                    print("     no words:", kind, m.answers.cards[card["id"]]["error"])
        ms.m = None
    for kind, w in [*waits.items(), ("all", sum(waits.values(), []))]:
        print(f"press to the first word, {kind}: {len(w)} times, half under {pct(w, .5):.2f} s, nine in ten under {pct(w, .9):.2f} s")
    print(f"{n} lines, {model.calls} model calls, ${model.usd:.4f}")


def main(which: str, show: bool, local: bool):
    asks, hits, extra, seconds, waits, usd, calls = 0, 0, 0, 0.0, [], 0.0, 0
    new_model, names = nova_model()
    print(names)
    if which == "press":
        return press(new_model)
    choose = lambda state, questions: None
    if local:
        decider = local_decider.LocalDecider(log=lambda *_: None)
        decider.warm()
        decider.wait_idle(120)
        choose = decider.ask_choice
    for name, (title, script) in {"tune": TUNE, "test": TEST, "fresh": FRESH}[which].items():
        lines = turns(script)
        r, model = play(title, script, new_model, choose, show)
        want = [i for i, ln in enumerate(lines) if ln.label == "user"]
        asks, hits, extra, seconds = asks + len(want), hits + len(r.hits), extra + len(r.extra), seconds + lines[-1].t1
        waits += r.hits.values()
        usd, calls = usd + model.usd, calls + model.calls
        print(f"{name:22} asks {len(r.hits)}/{len(want)}  cards {r.cards}  needless {len(r.extra)}  {lines[-1].t1:.0f} s", flush=True)
        print(*(f"     missed: {lines[i].text}" for i in want if i not in r.hits),
              *(f"     needless: {c}   <- {lines[i].text}" for i, c in r.extra), sep="\n")
    print(f"\nasks to the user with words to say: {hits}/{asks} ({100 * hits / asks:.0f}%)"
          f"\nneedless cards per hour: {extra / seconds * 3600:.1f} ({extra} in {seconds / 60:.0f} minutes)")
    if waits:
        print(f"end of the ask to the first words: half under {pct(waits, .5):.1f} s, nine in ten under {pct(waits, .9):.1f} s")
    print(f"{calls} model calls, ${usd:.4f}, per hour of call ${usd / seconds * 3600:.3f}")


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("tune", "test", "fresh", "press") or set(sys.argv[2:]) - {"local", "-v"}:
        sys.exit(__doc__)
    main(sys.argv[1], "-v" in sys.argv, "local" in sys.argv)
