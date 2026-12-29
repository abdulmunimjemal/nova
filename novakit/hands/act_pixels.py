"""act() steps at pixels of the last look image, or at a point the grounding model found: click, move, drag, scroll,
hold the mouse, and copy or inspect a region."""
from __future__ import annotations

import time

from novakit.hands import apps
from novakit.hands import axpost
from novakit.hands import axread
from novakit.hands import computer
from novakit.hands import windows
from novakit.hands.act_state import NEXT, STOP, ActRun, Step

ON_A_WINDOW = {"click", "drag", "scroll", "hold_mouse"}     # these land on whatever window is on top there


def _region(step: Step) -> tuple[float, float, float, float]:
    return tuple(float(step.get(k, 0)) for k in ("x", "y", "w", "h"))


def copy(run: ActRun, step: Step) -> str:
    """A region of the screen to the clipboard as a picture."""
    if not run.pixel_ok:
        return run.stop("the screen may have changed since the stop: take a new look first")
    run.hands._check("copy", step.fields, None)
    ok, said = run.hands.copy_region(*_region(step), dry_run=run.dry)
    return run.next(said) if ok else (run.miss(said) or NEXT)


def inspect(run: ActRun, step: Step) -> str:
    """A region of the screen, enlarged, for the model to look at."""
    if not run.pixel_ok:
        return run.stop("the screen may have changed since the stop: take a new look first")
    text, img = run.hands.inspect(*_region(step))
    if not img:
        run.miss(text)                   # the region could not be captured
        return NEXT
    run.hands.extra_images.append(img)
    return run.next(text)


def pixel_step(run: ActRun, step: Step) -> str:
    """A pixel step as it comes in the batch: refused when the last look may be out of date."""
    if not run.pixel_ok and "_global" not in step.fields:
        return run.stop("the screen may have changed since the stop: take a new look before pixel steps")
    out, pid = _at_point(run, step)
    if out == STOP:
        return STOP
    if pid:
        run.expect_pid = pid
    return NEXT


def click_xy(run: ActRun, step: Step) -> str | None:
    step.update(do="click")
    step.do = "click"
    out, _pid = _at_point(run, step)
    return out


def _at_point(run: ActRun, step: Step) -> tuple[str | None, int | None]:
    """click, move, drag, scroll or hold_mouse at a point. Returns (STOP or None, the app now in use in Drive)."""
    hands, do = run.hands, step.do
    try:
        x, y, end = _points(run, step)
    except computer.ActionError as e:
        return run.stop(str(e)), None
    except (KeyError, TypeError, ValueError):
        return run.stop(f"{do} needs x and y pixels"), None
    try:
        under = axread.element_at(x, y)
    except Exception:
        under = {}
    pid = _pid_there(run, x, y, under)
    button, count = str(step.get("button") or "left"), int(step.get("count") or 1)
    _judge(run, step, under, end, button, count)
    why = _behind_another_window(run, do, x, y, end)
    if why:
        return run.stop(why), None
    if hands.companion:
        try:
            hands.companion.point(x, y, step.get("label"))
            if do == "click":
                hands.companion.click_pulse(x, y)
        except Exception:
            pass
    what = {"click": f"{'double-' if count == 2 else 'triple-' if count == 3 else ''}"
                     f"{'' if button == 'left' else button + '-'}clicked",
            "move": "moved the pointer to", "drag": "dragged from", "scroll": "scrolled at",
            "hold_mouse": "pressed the mouse at"}[do]
    where = f"{int(step.get('x', x))},{int(step.get('y', y))}"
    if run.dry:
        run.log.append(f"would have {what} {where}")
        return None, None
    if run.mode == "drive":
        hands.front(pid)
        hands.barrier()
    if do == "hold_mouse" and run.in_background_to(pid):
        run.new_input(pid)                   # what is held belongs to the batch, which lets go of it at the end
    # Other input to the app under this point; the batch itself goes on with the input it had.
    inp = run.fresh_input(pid) if run.in_background_to(pid) else run.input
    failed = _send(run, step, inp, pid, (x, y), end, button, count)
    if failed:
        return run.stop(f"could not click at {where}: {failed}"), None
    hands._hid()
    run.log.append(f"{what} {where}"
                   + (f" to {int(step.get('x2', end[0]))},{int(step.get('y2', end[1]))}" if end else ""))
    return None, pid if run.mode == "drive" else None


def _scale(run: ActRun) -> float:
    """Look pixels per screen point."""
    screen = run.hands.screen
    return (screen.scale if screen else 1.0) or 1.0


def _points(run: ActRun, step: Step) -> tuple[float, float, tuple | None]:
    """Where the step is and, for a drag, where it ends, in global points."""
    hands, s = run.hands, step.fields
    x, y = s["_global"] if "_global" in s else hands._to_global(float(s["x"]), float(s["y"]))
    if step.do != "drag":
        return x, y, None
    if "x2" in s:
        return x, y, hands._to_global(float(s["x2"]), float(s["y2"]))
    scale = _scale(run)
    return x, y, (x + float(s.get("dx") or 0) / scale, y + float(s.get("dy") or 0) / scale)


def _pid_there(run: ActRun, x: float, y: float, under: dict) -> int | None:
    """The app the step goes to: the one being worked in, else the one at the point. Background asks the point first."""
    own = run.hands._own_pids
    pid = run.work_pid or under.get("pid") or windows.pid_at(x, y, own()) or apps.front_app().get("pid")
    if run.mode == "background":
        pid = (apps.app_pid(run.app) if run.app else None) or under.get("pid") or windows.pid_at(x, y, own()) or pid
    return pid


def _judge(run: ActRun, step: Step, under: dict, end: tuple | None, button: str, count: int):
    """The safety gate, on what is under the point (for a drag: where it is dropped)."""
    check, do = run.hands._check, step.do
    if do == "click":
        kind = {"right": "right_click", "middle": "middle_click"}.get(button) or \
            {2: "double_click", 3: "triple_click"}.get(count, "click")
        check(kind, {**step.fields, "text": "+".join(step.get("mods") or ())}, under or None)
    elif do == "drag":
        try:
            drop = axread.element_at(*end)
        except Exception:
            drop = None
        check("drag", step.fields, drop)
    elif do in ("move", "scroll", "hold_mouse"):
        check(do, step.fields, under or None)


def _behind_another_window(run: ActRun, do: str, x: float, y: float, end: tuple | None) -> str | None:
    """Drive, working in a named app: why the point is not on that app's window, or None."""
    hands = run.hands
    if run.mode != "drive" or not run.app or not hands.restrict_clicks or do not in ON_A_WINDOW:
        return None
    pid = apps.app_pid(run.app)
    if not pid:
        return None
    points = [(x, y)] + ([end] if end else [])

    def look():
        return windows.off_target(points, windows.click_stack(pid, hands._own_pids()), run.app, windows.pid_under)
    why = look()
    if why:                                   # behind another window: bring it forward and look once more
        hands.front(pid)
        apps.raise_app(pid)
        until = time.monotonic() + 0.4
        while why and time.monotonic() < until:
            why = look()
            if why:
                time.sleep(0.03)
    return why


def _send(run: ActRun, step: Step, inp, pid, at: tuple, end: tuple | None, button: str, count: int) -> str | None:
    """Post the step's input. Returns why it failed, or None."""
    hands, do, mods = run.hands, step.do, step.get("mods") or ()
    if do == "click":
        hands.clicked_at = time.monotonic()
        if run.mode == "background" and button == "left" and count == 1 and not mods and inp.held.empty:
            r = axpost.background_click(pid, *at)
            return None if r.get("ok") else str(r.get("error"))
        inp.click(*at, button, count, mods)
    elif do == "move":
        inp.move(*at)
    elif do == "drag":
        inp.drag(*at, *end, mods)
    elif do == "scroll":
        if "dx" in step.fields or "dy" in step.fields:     # exact pixels of the look image, sideways too
            scale = _scale(run)
            inp.scroll(*at, float(step.get("dx") or 0) / scale, float(step.get("dy") or 0) / scale)
        else:
            inp.scroll(*at, *line_scroll(step.get("direction", "down"), int(step.get("amount") or 3)), unit="line")
    elif do == "hold_mouse":
        inp.move(*at)
        inp.hold_mouse(button)
    return None


def line_scroll(direction: str, amount: int) -> tuple[int, int]:
    """(dx, dy) in lines for a scroll step: 3 lines for each unit, up to 60 units."""
    lines = max(1, min(amount, 60)) * 3
    return {"left": -lines, "right": lines}.get(direction, 0), {"up": -lines, "down": lines}.get(direction, 0)
