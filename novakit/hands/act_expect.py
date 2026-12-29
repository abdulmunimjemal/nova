"""Early stop for a batch of act() steps: a step may say what the screen should do after it (expect), and the batch
ends at the first step whose result is not that, so the model sees the fresh view and plans again instead of the
rest of the batch running blind.

expect is "same" (nothing on screen changes), "change" (something does), or words the text view must then show.
The check compares a cheap hash of the text view the code already reads (never a screenshot). A step without
expect is not checked, and a batch without any pays nothing."""
from __future__ import annotations

import hashlib

from novakit.hands.act_state import ActRun, Step, app_to_read

SAME, CHANGE = "same", "change"                 # the two words the act tool names; anything else is words to find
NOT_CHECKED = {"wait", "noop", "done", "inspect", "copy", "release", "release_mouse"}
MAX_EXPECT = 80


def wanted(step: dict) -> str:
    """The expect of a step as the model wrote it: "" when there is none."""
    v = step.get("expect")
    return " ".join(v.split())[:MAX_EXPECT] if isinstance(v, str) else ""


def view_hash(view: str) -> str:
    """Same text, same hash. The pointer line moves with the mouse and says nothing about the screen."""
    lines = [ln.rstrip() for ln in str(view or "").splitlines() if not ln.startswith("Pointer:")]
    return hashlib.blake2b("\n".join(lines).encode("utf-8", "replace"), digest_size=8).hexdigest()


def judge(want: str, before: str, view: str) -> str:
    """"" when the view is what the step said it would be, else what was wrong, in a few words."""
    now, key = view_hash(view), want.casefold()
    if key == SAME:
        return "" if now == before else "the screen changed"
    if key == CHANGE:
        return "" if now != before else "the screen did not change"
    if " ".join(key.split()) in " ".join(str(view).casefold().split()):
        return ""
    return f"the view does not show {want!r}"


def read(run: ActRun) -> str | None:
    """The text view once the steps so far have taken effect, or None when it cannot be read."""
    hands = run.hands
    try:
        run.flush_web()
        run.until_still()
        return hands.see() if hands.web_only else hands.see(app_to_read(run))      # the app the steps went to
    except Exception:
        return None


def before(run: ActRun, i: int, step: dict, last: bool) -> None:
    """Before step i: the view the step is judged against, when it has an expect and an earlier step could have
    changed the screen since the one read last."""
    if last or run.dry or not wanted(step) or step.get("do") in NOT_CHECKED or run.read_after == i - 1:
        return
    view = read(run)
    run.read_hash = None if view is None else view_hash(view)
    run.read_after = i - 1


def after(run: ActRun, i: int, step: Step, last: bool) -> bool:
    """After step i: True when the batch must end here (the reason is in the log)."""
    want = wanted(step.fields)
    if last or run.dry or not want or step.do in NOT_CHECKED:
        return False
    view = read(run)
    prior, run.read_hash = run.read_hash, None if view is None else view_hash(view)
    run.read_after = i
    if view is None or prior is None:
        return False
    bad = judge(want, prior, view)
    if not bad:
        return False
    run.stop(f"stopped after step {i + 1} ({step.name}): expected {want!r} but {bad}; the steps after it were not "
             "run. Plan again from the view below")
    run.why = "no_change" if bad == "the screen did not change" else "step_failed"
    return True
