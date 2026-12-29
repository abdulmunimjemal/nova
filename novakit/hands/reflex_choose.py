"""{do: react, choose, options, x, y}: a quick choice for each item as it shows, made on this Mac, with no call to the
main model in between. For a stream of items that each need a small judgment rather than thought: a word seen before
or new, a request to accept or decline, a mail to keep or archive, a row to approve or skip.

The model writes the question once and names the controls that answer it (options: their words, or {answer: words}),
and points at where each item shows. Nova reads the text there, asks the local decision model the question about
it (about 60 ms), clicks the control of the answer, waits for the screen to settle and reads the next item. The
question is the model's, so nothing here knows any task, site or app. Beside the item the local model is told how
many times the same text showed before in this run, a plain fact about the stream.

An answer the local model is not sure of (SURE), no text where it points, no answer in time, a missing control or
the run's usual stops end the run and hand the item back to the model, with why. Each click is an ordinary checked
click step, so the safety rules hold for every one.
"""
from __future__ import annotations

import time
from collections.abc import Callable

from novakit.hands import axread
from novakit.hands.act_state import NEXT, STOP, ActRun, Step
from novakit.hands.reflex import NAMED_POLL_S, Tally, _front_pid, _limits

SURE = 0.6                # the local model's answer is acted on only this sure; below it the model decides the item
FIRST_WAIT_S = 20.0       # the first answer may wait for the local model to load
WAIT_S = 2.0              # every later answer


def options_of(step: Step) -> dict[str, str] | None:
    """{answer: the words of its control}; None when there are fewer than two distinct answers."""
    raw = step.get("options")
    if isinstance(raw, list):
        raw = {str(o): str(o) for o in raw}
    if not isinstance(raw, dict):
        return None
    out = {str(k).strip(): str(v).strip() for k, v in raw.items() if str(k).strip() and str(v).strip()}
    return out if len(out) >= 2 and len({k.lower() for k in out}) == len(out) else None


def situation(question: str, text: str, seen: int, so_far: int) -> str:
    before = (f"yes, this exact item already showed earlier in this run ({seen} time{'s' if seen > 1 else ''} before)"
              if seen else "no, this is the first time this item shows in this run")
    return f"The task: {question}\nThe item now: \"{text}\"\nShown before: {before}. Items so far: {so_far}."


def react_choose(run: ActRun, step: Step, click_step: Callable[[ActRun, Step], str | None]) -> str | None:
    hands, question, options = run.hands, str(step.get("choose") or "").strip(), options_of(step)
    chooser = getattr(hands, "chooser", None)
    if not question or options is None:
        return run.stop("react with choose needs the question and at least two options (the words of their controls)")
    if chooser is None:
        return run.stop("no local decision model is on: decide each item yourself")
    try:
        gx, gy = hands._to_global(float(step.get("x")), float(step.get("y")))
    except (TypeError, ValueError):
        return run.stop("react with choose needs x and y where each item shows in the last look")
    if run.dry:
        run.log.append(f"would have answered {question!r} for each item at {int(step.get('x'))},{int(step.get('y'))}")
        return NEXT
    count, seconds, idle = _limits(step)
    tally, history, picked = Tally(), [], {a: 0 for a in options}
    start = tally.last_seen = time.monotonic()
    while tally.clicks < count:
        now = time.monotonic()
        if now - start > seconds or now - tally.last_seen > idle:
            tally.why = f"the {seconds:.0f} s limit" if now - start > seconds else f"no item for {idle:.1f} s"
            break
        why = hands._stop_reason(run.t_mark, run.work_pid, deep=True)
        if why:
            tally.why = f"stopped: {why}"
            break
        text = _read(gx, gy)
        if not text:
            time.sleep(NAMED_POLL_S)
            continue
        tally.last_seen = time.monotonic()
        answer, sure = _ask(chooser, question, text, history, list(options), FIRST_WAIT_S if not history else WAIT_S)
        if answer is None or sure < SURE:
            tally.why = (f"handed back: the local model {'gave no answer' if answer is None else f'was not sure ({sure:.0%} {answer})'}"
                         f" about {text[:80]!r}; decide it yourself")
            break
        why = _click(run, hands, options[answer], click_step)
        if why:
            tally.why = why
            break
        history.append(text)
        picked[answer] += 1
        tally.last_click = time.monotonic()
        tally.first_at = tally.first_at or tally.last_click
        tally.clicks += 1
        run.until_still()                       # the next item shows (it may be the same words again)
    else:
        tally.why = f"{count} items"
    each = ", ".join(f"{a} {n}" for a, n in picked.items())
    run.log.append(f"answered {tally.clicks} items ({each}), ended by {tally.why}; look to see the result")
    return STOP if tally.why.startswith(("stopped:", "handed back:")) else NEXT


def _read(gx: float, gy: float) -> str:
    try:
        return axread.text_at(gx, gy)
    except Exception:
        return ""


def _ask(chooser, question: str, text: str, history: list, labels: list, wait_s: float) -> tuple[str | None, float]:
    ask = chooser.ask_choice(situation(question, text, history.count(text), len(history)), {"pick": (question, labels)})
    got = ask.wait(wait_s) if ask is not None else None
    probs = (got or {}).get("pick") or {}
    if not probs:
        return None, 0.0
    best = max(probs, key=probs.get)
    return best, float(probs[best])


def _click(run: ActRun, hands, words: str, click_step) -> str:
    """Click the control with those words, found again each time (a page may draw it anew); "" when done, else why not."""
    found = hands.resolve_target(words, run.work_pid or _front_pid(), typing=False)
    if not found.get("id"):
        return f"handed back: no control {words!r} on screen"
    if click_step(run, Step({"do": "click", "id": found["id"]}, "click", found["id"])) == STOP:
        return f"stopped: {run.log[-1] if run.log else f'the click on {words!r} failed'}"
    return ""
