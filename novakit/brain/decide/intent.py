"""The intent of a short utterance, decided by the local model (novakit/brain/decide/local.py, decider.intent).

One forward pass on a cached system prefix, then a softmax over seven one-letter labels: stop, yes, no, sleep,
command, question, other (not for Nova: room talk, TV, garbled). The context (is Nova speaking or working, did it
just ask a question, is it awake) goes in the suffix, after the cached part. bench/short_intent_bench.py measures
this prompt on this Mac.

What the answer may do on its own (the rest of Nova decides everything else, as before):
- an utterance without the wake word that is surely "other" is dropped before the cloud check.
Stops, yes and no are decided in novakit/brain/decide/orders.py; here they only go to the log.
The pure rules here are tested without a model.
"""
from __future__ import annotations

import re

LETTERS = ("A", "B", "C", "D", "E", "F", "G")
NAMES = ("stop", "yes", "no", "sleep", "command", "question", "other")
BY_LETTER = dict(zip(LETTERS, NAMES))
MODES = ("off", "shadow", "live")
OTHER_DROP_P = 0.8            # "other" drops an utterance only this sure
WAIT_S = 0.15                 # the longest a turn waits for the answer; later, Nova carries on as before
MAX_WORDS = 24                # longer utterances are not asked (the bench measured short ones)
MAX_TEXT = 300
LAST_LINE = 120               # characters of Nova's last question in the context

SYSTEM = """You sort one short utterance heard by a voice assistant named Nova into one intent.
A stop: stop talking or stop what you are doing (stop, enough, hold on, wait, shut up, cancel everything)
B yes: agreeing to what Nova just asked (yes, yeah, sure, go ahead, do it, okay)
C no: refusing what Nova just asked (no, nope, don't, never mind, not now)
D sleep: Nova should go to sleep or stop listening (go to sleep, goodnight, that's all, thanks that's it, stop listening)
E command: an instruction for the Mac or Nova to do something (open Safari, volume down, next slide, remind me...)
F question: a question for Nova to answer (what time is it, what's the weather, who is...)
G other: not for Nova: talk with other people, TV, half sentences, garbled or meaningless speech, or a bare
  "uh huh" or remark when Nova asked nothing
Rules: "enough", "wait" and "hold on" are always A, never B or D. B and C only answer a question Nova just asked.
Nova asleep only means nobody spoke to it lately: a command or a question can still be for it (E or F).
Answer with one letter."""


def context(*, speaking: bool = False, working: bool = False, awake: bool = True, asked: str = "") -> str:
    """The suffix lines before the utterance: Nova's state, short and in the same words every time."""
    state = "speaking" if speaking else "working on a task" if working else "awake and idle" if awake else "asleep"
    lines = [f"Nova is {state}."]
    q = " ".join(str(asked or "").split())
    if q:
        q = q if len(q) <= LAST_LINE else "..." + q[-LAST_LINE:]
        lines.append(f'Nova just asked: "{q}"')
    else:
        lines.append("Nova asked nothing.")
    return "\n".join(lines)


COMMON_STATES = tuple(context(speaking=sp, working=wk, awake=aw)
                      for sp, wk, aw in ((True, False, True), (False, True, True), (False, False, True),
                                         (False, False, False)))


def prefix_text(ctx: str) -> str:
    """The part after the system text that is the same for every utterance in this state: cached per state."""
    return (ctx + "\n" if ctx else "") + "Utterance:"


def suffix_text(text: str, tail: str) -> str:
    """The words, then the chat template's closing part and "Answer:". The empty thinking block some templates
    add is left out: the suffix stays short, and a pass over 16 tokens or fewer is about twice as fast with MLX on
    this Mac (measured 18 Dec 2026: 42 ms against 85 ms for the 4B model)."""
    t = " ".join(str(text or "").split())[:MAX_TEXT]
    return f" {t}" + (tail.split("<think>", 1)[0] if "<think>" in tail else tail) + "Answer:"


def worth_asking(text: str) -> bool:
    n = len(re.findall(r"[^\W_]+", text or ""))
    return 0 < n <= MAX_WORDS


def threshold(cfg: dict) -> float:
    try:
        return min(0.99, max(0.3, float(cfg.get("intent_threshold", 0.7))))
    except (TypeError, ValueError):
        return 0.7


def sure(res: dict | None, label: str, p: float) -> bool:
    return bool(res) and res.get("status") == "ok" and res.get("label") == label and float(res.get("p") or 0) >= p


def not_for_nova(res: dict | None, cfg: dict) -> bool:
    """Speech without Nova's name while it talks or works: surely meant for somebody else."""
    return cfg.get("intent") == "live" and sure(res, "other", max(threshold(cfg), OTHER_DROP_P))


def heard_may_drop(cfg: dict, *, named: bool, ptt: bool, typed: bool, near: bool, asked: bool,
                   gate_next: bool) -> bool:
    """Could the intent drop this idle-time utterance? Only then does the turn wait for it. Live only, no wake
    word, push to talk or command box, not a near miss of the wake word, not an answer to Nova's question, and
    only when the cloud check would run next (gate_next)."""
    return cfg.get("intent") == "live" and gate_next and not (named or ptt or typed or near or asked)


def heard_action(res: dict | None, cfg: dict, **flags) -> str | None:
    """An utterance while Nova is idle: "drop" when it is surely not for Nova and heard_may_drop, else None."""
    if not heard_may_drop(cfg, **flags):
        return None
    return "drop" if sure(res, "other", max(threshold(cfg), OTHER_DROP_P)) else None
