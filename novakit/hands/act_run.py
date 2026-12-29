"""Run one batch of act() steps in order: get ready, send each step to the function for its kind, let go of what is
held, check what was typed, and read the app again. What the steps share is in act_state.py."""
from __future__ import annotations

import time

from novakit.hands import act_app
from novakit.hands import act_expect
from novakit.hands import act_state
from novakit.hands import act_keys
from novakit.hands import act_pixels
from novakit.hands import act_result
from novakit.hands import act_web
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import computer
from novakit.hands import reflex
from novakit.hands import reflex_choose
from novakit.hands import inputs
from novakit.hands import saved
from novakit.hands import stepclock
from novakit.hands import webpage
from novakit.hands.act_state import CLICK_STEPS, MUTATING, NEXT, STOP, ActRun, Step

STEP_PAUSE_S = 0.03                                    # after a step that did something, before the next one
TO_FOCUS = {"key", "type", "insert", "paste_text"}     # without a target these go to whatever has the focus
KEYS_TO_FOCUS = {"key", "type", "insert", "hold"}
# At a point the grounding model found there is no control to ask, so these are real clicks there.
CLICK_AT_POINT = {"double_click": {"count": 2}, "right_click": {"button": "right"}, "menu": {"button": "right"},
                  "focus": {}, "type": {}}
DESCRIBED = {"click", "double_click", "right_click", "type", "focus", "move", "drag", "point", "menu"}
PIXEL_STEPS = {"click", "move", "drag", "scroll", "hold_mouse"}
NEED_ELEMENT = {"click", "type", "focus", "menu", "scroll", "double_click", "right_click", "drag", "move",
                "middle_click", "triple_click"}
NEED_ENABLED = {"click", "type", "double_click", "right_click", "drag", "middle_click", "triple_click", "menu"}
NEED_FRONT = NEED_ELEMENT | {"key", "insert", "hold", "release"}

# Steps that name their own target, and steps on one control, the focus or a window.
OWN_TARGET = {"copy": act_pixels.copy, "inspect": act_pixels.inspect, "menu_pick": act_app.menu_pick,
              "open": act_app.open_target, "react": lambda run, step: (reflex_choose.react_choose if step.get("choose") else reflex.react)(run, step, _one_step)}
APP_STEPS = {"click": act_app.click, "focus": act_app.focus, "scroll": act_app.scroll, "menu": act_app.menu,
             "drag": act_app.drag, "move": act_app.move, "double_click": act_app.other_click,
             "right_click": act_app.other_click, "middle_click": act_app.other_click,
             "triple_click": act_app.other_click, "window": act_app.window, "wait": act_app.wait,
             "click_xy": act_pixels.click_xy, "type": act_keys.type_text, "insert": act_keys.type_text,
             "paste_text": act_keys.paste_text, "key": act_keys.key, "hold": act_keys.hold,
             "release": act_keys.release, "hold_mouse": act_keys.hold_mouse, "release_mouse": act_keys.release_mouse}


def run_batch(run: ActRun, steps: list) -> act_result.ActResult:
    """Run the steps and return what happened plus a fresh view of the app. Raises inputs.Stopped when the user or
    Esc stops it, NeedsApproval when a step waits for a spoken yes."""
    refused = _get_ready(run, steps)
    if refused:
        return act_result.note("not_run", refused)
    hands = run.hands
    folder = getattr(hands, "downloads", None)
    files = saved.snapshot(folder)
    began = time.monotonic()
    try:
        _run_steps(run, steps)
    finally:
        released = run.input.release_all()
        hands._live_input = None
        if released:
            run.log.append("let go of " + ", ".join(released))
    run.flush_web()
    hands.barrier()
    clobbered = run.clobbered()                  # nothing typed earlier in the batch got overwritten later
    if clobbered:
        run.log.extend(clobbered)
        run.broke = True
    stop = hands._stop_reason(run.t_mark)
    if stop and not run.dry:
        raise inputs.Stopped(stop)
    hands.settle(run.url0, began)                # let the app update (and a page load finish), then read it again
    stepclock.mark(hands, "page_wait")
    came = saved.arrived(folder, files)
    stepclock.mark(hands, "downloads")
    if came:
        run.log.append(came)
    view = hands.see() if hands.web_only else hands.see(act_state.app_to_read(run))
    stepclock.mark(hands, "view")
    status = "failed" if run.broke else "dry" if run.dry else "done"
    return act_result.ActResult(status, "; ".join(run.log) or "nothing", act_result.DRY if run.dry else act_result.DONE,
                                view, broke_at=run.broke_at, why=run.why)


def _get_ready(run: ActRun, steps: list) -> str | None:
    """Find the app and set up its input. Returns why nothing can run, or None."""
    hands, app = run.hands, run.app
    run.computer = computer.Computer() if not hands.web_only else None
    run.t_mark = hands._mark()
    run.named = apps.app_pid(app) if app and not hands.web_only else None
    if app and not hands.web_only and not run.named and not any(s.get("do") == "open" for s in steps):
        return f"{app} is not running; open it first."
    run.work_pid = run.named or hands.last_pid   # steps without an id go to the named app, never a stale one
    wrong = hands._wrong_front(steps, run.named)
    if wrong:
        return wrong
    if not any(s.get("do") == "open" for s in steps if isinstance(s, dict)):
        run.expect_pid = run.work_pid            # another app coming forward during the batch stops its keys too
    run.pixel_ok = not (hands.stopped_at and hands.stopped_at > hands.last_look_at)
    if hands.companion and not hands.web_only:   # Nova's own cursor shows where each web step happens
        run.web_frames = webpage.web_frames([str(x.get("id") or "") for x in steps
                                             if isinstance(x, dict) and str(x.get("id") or "").startswith("w")])
    if hands.web_only or hands.last_mode == "web":
        try:
            run.url0 = webpage.chrome_js("location.href")
        except Exception:
            run.url0 = None
    run.input = inputs.Input(run.mode if not hands.web_only else "dry_run", pid=run.work_pid,
                             check=hands._checker(run.t_mark))
    hands._live_input = run.input
    return None


def _run_steps(run: ActRun, steps: list):
    """The steps in order, until one stops the batch. Counts the click steps that ran and the one that failed."""
    hands = run.hands
    for i, s in enumerate(steps):
        hands.clicks[0] += run.clicking              # the click step before this one ran
        last = i == len(steps) - 1
        act_expect.before(run, i, s, last)
        step = Step(s, str(s.get("do") or ""), str(s.get("id") or ""))
        out = _one_step(run, step)
        if out == STOP:
            run.broke = True
            run.broke_at, run.why = i, run.why or "step_failed"
            break
        if s.get("do") in MUTATING:
            run.stepped(time.monotonic())            # a page step is noted again when it is really sent
        if act_expect.after(run, i, step, last):
            run.broke_at = i
            break
        if out != NEXT:
            time.sleep(STEP_PAUSE_S)
    else:
        hands.clicks[0] += run.clicking
        run.clicking = False
    if run.clicking:                                 # the batch ended at a click step that failed
        hands.clicks = [n + 1 for n in hands.clicks]


LOCATORS = ("id", "target", "x", "y")


def at_focus(step: Step) -> Step:
    """The same step aimed at whatever has the focus: nothing in it points at an element any more, so it cannot find the
    button it was aimed at again."""
    return Step({k: v for k, v in step.fields.items() if k not in LOCATORS}, step.do, "")


def _one_step(run: ActRun, step: Step) -> str | None:
    """Check that the batch may go on, find what the step is for, and run it."""
    hands = run.hands
    run.clicking = step.do in CLICK_STEPS and not run.dry
    if step.do in ("noop", "done"):
        return NEXT
    if _may_go_on(run, step) == STOP:
        return STOP
    if run.work_pid and run.in_background_to(run.work_pid):
        run.new_input(run.work_pid)
    if _find_described(run, step) == STOP:
        return STOP
    if hands.web_only and not step.target.startswith("w"):
        return act_web.bench_step(run, step)         # the headless bench: page only
    if step.target.startswith("w"):
        opened = act_web.opens_field(run, step) if step.do == "type" else False
        if opened == STOP:
            return STOP
        if opened:                                   # clicked; the text goes to the field that has the focus now
            return _one_step(run, at_focus(step))
        return act_web.page_step(run, step)
    run.flush_web()
    if "_global" in step.fields and step.do in CLICK_AT_POINT:
        point = Step({**step.fields, "do": "click", **CLICK_AT_POINT[step.do]}, "click", "")
        out = act_pixels.pixel_step(run, point)
        if out == STOP or step.do != "type":
            return out
        step.fields = {k: v for k, v in step.fields.items() if k not in ("_global", "target")}    # now into the focus
    if "_global" in step.fields or ("x" in step.fields and "y" in step.fields and step.do in PIXEL_STEPS):
        return act_pixels.pixel_step(run, step)
    if step.do in OWN_TARGET:
        return OWN_TARGET[step.do](run, step)
    if _find_element(run, step) == STOP or _bring_front(run, step) == STOP:
        return STOP
    if step.do not in APP_STEPS:
        return run.stop(f"unknown step {step.do!r}")
    return APP_STEPS[step.do](run, step)


def _may_go_on(run: ActRun, step: Step) -> str | None:
    """The checks before any step: the click before it landed, its id is in the app in use, nobody stopped the run."""
    hands, do, target = run.hands, step.do, step.target
    if do in TO_FOCUS and not (target or step.get("target") or hands.web_only):
        run.flush_web()
        if hands._click_missed(run.work_pid):
            hands.missed_click = hands.click_step
            return run.stop(f"stopped before {do}: could not see the click before it change anything on screen, and "
                            "no text field has the focus, so the keys were not sent. Look again or aim elsewhere; if "
                            "the target was already selected, send the keys without the click")
    if do != "wait":
        hands.clicked_at = None
    if run.clicking:
        hands.click_step = step.fields
    if target.startswith("e") and run.work_pid and (run.opened_here or run.named) and not hands.web_only:
        owner = axtable.id_pid(target)
        if owner and owner != run.work_pid:
            return run.stop(f"stopped before {do} {target}: {target} is in another app ({apps.app_name(owner)}), "
                            "not the app in use; look at the app in use first and use its ids")
    stop = hands._stop_reason(run.t_mark, run.expect_pid, deep=do in KEYS_TO_FOCUS and not target)
    if stop:
        run.flush_web()
        raise inputs.Stopped(stop)
    return None


def _find_described(run: ActRun, step: Step) -> str | None:
    """A target in words ("the Send button") becomes an id, or a point the grounding model found (Freefall's
    fallbacks). Steps with an id or pixels pass through."""
    hands = run.hands
    if step.get("target") and not step.target and step.do in DESCRIBED and "x" not in step.fields:
        run.until_still()                            # a control on the screen an earlier step brings up
        r = hands.resolve_target(step.get("target"), run.work_pid or apps.front_app().get("pid"), typing=step.do == "type")
        if r.get("ask"):
            run.flush_web()
            options = "; ".join(f"{i}. {c['id']} {(c.get('role') or '')[2:]} {c.get('title')!r}"
                                for i, c in enumerate(r["ask"][:6], 1))
            return run.stop(f"which one did you mean by {step.get('target')!r}? {options}. Use the id")
        if r.get("error"):
            run.flush_web()
            return run.stop(r["error"])
        if r.get("id"):
            step.target = r["id"]
            step.update(id=r["id"])
        else:
            step.update(_global=tuple(r["point"]))
        if step.do == "point":
            step.do = "click"
    elif step.do == "point":
        if not step.target and "x" not in step.fields:
            return run.stop("point needs a target in words, an id or pixels")
        step.do = "click"
    return None


def _find_element(run: ActRun, step: Step) -> str | None:
    """Look up the element behind an app id and the app the step goes to; refuse one that is gone or disabled."""
    target = step.target
    step.found = axtable.lookup(target) if target else None
    if step.found:
        run.work_pid = ax.pid_of(step.found[0]) or run.work_pid
        step.el = axread.describe(step.found[0])
    if target and not step.found and step.do in NEED_ELEMENT:
        return run.stop(f"{target} is gone or changed ({ax.last_error}); read the app again")
    if step.el and step.el.get("enabled") is False and step.do in NEED_ENABLED:
        return run.stop(f"refused: {target} is disabled")   # Freefall element_disabled
    step.pid = run.work_pid or apps.front_app().get("pid")
    if run.in_background_to(step.pid):
        run.new_input(step.pid)
    return None


def _bring_front(run: ActRun, step: Step) -> str | None:
    """Drive: the app comes to the front before anything is sent to it, like a person working in it."""
    hands, pid = run.hands, step.pid
    if step.do not in NEED_FRONT or run.mode != "drive":
        return None
    if step.found:
        apps.bring_forward(step.found[0])
        run.expect_pid = ax.pid_of(step.found[0]) or run.expect_pid
        return None
    hands.front(pid)
    if step.do in KEYS_TO_FOCUS and not step.target:
        fp = apps.front_app().get("pid")
        if fp != pid:          # keys must never land in another app (a terminal, a chat)
            time.sleep(0.12)
            hands.front(pid)
            fp = apps.front_app().get("pid")
        if fp != pid:
            return run.stop(f"stopped: could not bring {run.app or 'the app'} to the front, so I did not send "
                            f"keys to {apps.front_app().get('name') or 'another app'}")
    run.expect_pid = pid or run.expect_pid
    return None
