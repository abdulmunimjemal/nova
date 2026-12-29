"""What a step of a task looks like to the check: its signature and words, the defaults, the phrases that mean complete or recoverable, and what is said when a task fails."""
from __future__ import annotations

import json
import re
from novakit.safety import redact


COMPLETE_MEANS = ("Complete means that everything the task asks for, every part and every step, is visibly in its final "
                  "state. Something only started or halfway is not complete. Neither is a result with something wrong "
                  "left in it: duplicated, garbled or misplaced content, leftovers, placeholders, or more than was "
                  "asked.")


# No step limit: a task that stops moving gets another way to try, one after the other, each with a
# harder think (effort). Only when all of them changed nothing does Nova say so, in plain words.
RECOVERIES = 6
_HARMLESS = re.compile(r"changed since the last look|look again|is disabled|off_target_window|stale", re.I)
OTHER_WAYS = (
    "Change the way: if you used an element's id, click it by position from the picture, and the other way round.",
    "Change the way: use the keyboard (tab, return, arrows, a shortcut, the menu bar) instead of the pointer.",
    "Look at the whole picture again as if for the first time: does this control belong to the task at all? "
    "Work out what each part of the screen is for, then use another part, or the content itself.",
    "Reload the page or open it again, then start from its first state.",
    "Use another route to the same result: another page or app that does this.",
    "Think about what the user really wants and take the shortest way there that you have not tried.",
)


VERY_UNLIKELY = 0.1          # the done check below this: say what it saw and fix only what is missing
SAME_ROUNDS_LIMIT = 4         # the same actions this many rounds in a row: stuck, whatever the screen does
DEFAULTS = {
    "max_seconds": 0.0,              # 0: no time limit
    "max_rounds": 0,                 # 0: no limit (a number counts rounds since the last progress)
    "verify_done": True,
    "done_threshold": 0.5,
    "early_done_threshold": 0.8,     # 0 turns the early check off
    "replan_check": True,
    "replan_threshold": 0.6,
    "replan_min_area": 0.02,
    "settle_s": 0.8,
    "max_refusals": 2,
}


NO_CHANGE_CLICKS = {"click", "double_click", "click_xy", "right_click"}
RETURN_KEYS = {"return", "enter", "kp_enter"}


def step_sig(step) -> str:
    if not isinstance(step, dict):
        return repr(step)
    s = {k: v for k, v in step.items() if k not in ("approved", "label")}
    try:
        return json.dumps(s, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(s)


def step_desc(step) -> str:
    """A step for feedback and logs: never the text it types."""
    if not isinstance(step, dict):
        return "a step"
    do = str(step.get("do") or step.get("action") or "?")
    bits = [do]
    if step.get("id"):
        bits.append(str(step["id"]))
    if do == "type":
        bits.append(redact.chars(len(str(step.get("text") or ""))))
        if step.get("submit"):
            bits.append("then return")
    elif do == "key":
        bits.append(str(step.get("keys") or ""))
    elif do == "click_xy":
        bits.append(f"{step.get('x')},{step.get('y')}")
    elif do == "scroll":
        bits.append(str(step.get("direction") or ""))
    return " ".join(b for b in bits if b)


def presses_return(step) -> bool:
    if not isinstance(step, dict):
        return False
    do = str(step.get("do") or "")
    if do == "type" and step.get("submit"):
        return True
    return do == "key" and str(step.get("keys") or "").strip().lower() in RETURN_KEYS


_CIRCLES = "I think I'm going in circles on this one. I tried it several ways and it isn't moving. Any hint?"
FAILURE_SPOKEN = {        # never a count of steps, never typed text
    "refused": "I'm not allowed to do that step, so I left it there.",
    "max_rounds": _CIRCLES,
    "stuck": _CIRCLES,
    "timeout": "That took longer than the time you gave me, so I stopped.",
    "unverified": "I'm not sure that worked: the screen doesn't show it yet.",
}


def failure_message(status: str) -> str:
    """What Nova says when a screen task ends without done (session.py failure_message, in spoken words)."""
    return FAILURE_SPOKEN.get(status, "The task failed.")
