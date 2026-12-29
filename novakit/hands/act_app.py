"""act() steps on an app's own controls and windows: open, menu_pick, click, focus, scroll, menu, drag, move, the other
clicks, window and wait. Accessibility first; where it cannot, real mouse input at the control's exact centre."""
from __future__ import annotations

import re
import time

from novakit.hands import act_pixels
from novakit.hands import actgrammar
from novakit.hands import apps
from novakit.hands import axact
from novakit.hands import axmenu
from novakit.hands import axpost
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import opener
from novakit.hands import webpage
from novakit.hands import windows
from novakit.hands.act_state import NEXT, SHORT_WAIT_S, ActRun, Step, centre


# ------------------------------------------------------------------ steps that name their own target
def menu_pick(run: ActRun, step: Step) -> str:
    """A menu bar command by its path ("Insert > Rows"): pressed through Accessibility, no clicks, judged by the safety
    gate like a click on a button with that name."""
    raw = step.get("path") or step.get("name") or step.get("menu") or ""
    path = [p.strip() for p in (raw if isinstance(raw, list) else re.split(r"\s*>\s*", str(raw))) if str(p).strip()]
    shown = " > ".join(path)
    pid = run.work_pid or apps.front_app().get("pid")
    item = axmenu.find_menu_item(pid, path) if pid and path else None
    if item is None:
        return run.stop(f"no menu item {shown or '(no path)'} in this app")
    info = axmenu.menu_item_info(item)
    if not info["enabled"]:
        return run.stop(f"the menu item {shown} is greyed out here")
    run.hands._check("click", step.fields, {"role": "AXMenuItem", "title": info["title"], "ancestor": " ".join(path[:-1])})
    if not run.dry and not axmenu.press_menu_item(item):
        return run.stop(f"could not press {shown}")
    return run.next(f"chose {shown}")


def open_target(run: ActRun, step: Step) -> str:
    """An app, folder, web address or mail draft. After an app the batch goes on in that app."""
    name = str(step.get("name") or step.get("text") or run.app or "")
    run.hands._check("open", {**step.fields, "text": name}, None)
    res = opener.open_target(name, activate=(run.mode == "drive"), dry_run=run.dry)
    if not res.get("ok"):
        return run.stop(f"could not open {name}: {res.get('error')}")
    what = {"draft": "a mail draft", "url": res.get("url"), "folder": f"the folder {res.get('path')}",
            "app": res.get("name") or name}.get(res.get("kind"), name)
    if run.dry:
        return run.next(f"would open {what}")
    if res.get("kind") == "app" and res.get("pid"):
        run.work_pid = res["pid"]
        run.opened_here = True
        if run.mode == "drive":
            if not _came_to_front(run):
                return run.stop(f"opened {what}, but {apps.front_app().get('name') or 'another app'} is in "
                                "front; check before going on")
            run.expect_pid = run.work_pid
    return run.next(f"opened {what}" + (" in the background" if run.mode == "background" else ""))


def _came_to_front(run: ActRun) -> bool:
    """Freefall _app_check: the opened app must be in front before the next step."""
    for _ in range(25):
        if apps.front_app().get("pid") == run.work_pid:
            break
        time.sleep(0.04)
    if apps.front_app().get("pid") != run.work_pid:
        run.hands.front(run.work_pid)
    return apps.front_app().get("pid") == run.work_pid


# ------------------------------------------------------------------ steps on one control
def click(run: ActRun, step: Step) -> str | None:
    """The control's own press action, else a click at its centre."""
    hands, target = run.hands, step.target
    hands._check("click", step.fields, step.el)
    f = axtable.frame_of(target)
    hands._show(f, "click", step.title)
    if run.dry:
        return run.next(f"would click {target} {(step.el or {}).get('title', '')!r}")
    hands.barrier()
    hands.clicked_at = time.monotonic()
    if axact.press(target):
        run.log.append(f"clicked {target}")
        return None
    if not f:
        return run.stop(f"could not click {target}")
    if run.mode == "background":
        r = axpost.background_click(step.pid, *centre(f))
        if not r.get("ok"):
            return run.stop(f"could not click {target}: {r.get('error')}")
    else:
        run.input.click(*centre(f), "left", 1, step.get("mods") or ())
        hands._hid()
    run.log.append(f"clicked {target} (at its exact centre)")
    return None


def other_click(run: ActRun, step: Step) -> str | None:
    """double_click, triple_click, right_click and middle_click."""
    hands, do, target = run.hands, step.do, step.target
    f = axtable.frame_of(target) if target else None
    if not f:
        return _needs_a_place(run, step)
    hands._check(do, step.fields, step.el)
    hands._show(f, "click", step.title)
    if run.dry:
        return run.next(f"would {step.name} {target}")
    hands.barrier()
    hands.clicked_at = time.monotonic()
    if do == "right_click" and run.mode == "background" and run.input.held.empty and axact.show_menu(target):
        return run.next(f"opened the menu of {target}")      # AX first (Executor: AXShowMenu)
    button = {"right_click": "right", "middle_click": "middle"}.get(do, "left")
    count = {"double_click": 2, "triple_click": 3}.get(do, 1)
    run.input.click(*centre(f), button, count, step.get("mods") or ())
    run.log.append(f"{do.replace('_', '-')}ed {target}")
    hands._hid()
    return None


def move(run: ActRun, step: Step) -> str | None:
    """The pointer over a control, so its tooltip or menu shows."""
    f = axtable.frame_of(step.target) if step.target else None
    if not f:
        return _needs_a_place(run, step)
    run.hands._show(f, "click", step.title)
    if not run.dry:
        run.input.move(*centre(f))
    run.log.append(("would hover over " if run.dry else "pointer over ") + step.target)
    run.hands._hid()
    return None


def drag(run: ActRun, step: Step) -> str | None:
    """Drag a control onto another one (to), onto visible text (to_text), or by dx, dy points."""
    hands, target = run.hands, step.target
    f = axtable.frame_of(target) if target else None
    if not f:
        return _needs_a_place(run, step)
    if step.get("to_text") and not step.get("to"):          # drop on visible text, as on web pages
        on = axtable.find(str(step.get("to_text")), run.work_pid, limit=1) if run.work_pid else []
        if on:
            step.update(to=on[0]["id"])
    to = step.get("to")
    drop = axtable.lookup(str(to)) if to else None
    if not drop and step.get("dx") is None and step.get("dy") is None:
        return run.stop(f"nothing was dragged: could not find {step.get('to_text') or to or 'where to'} to drop on")
    hands._check("drag", step.fields, axread.describe(drop[0]) if drop else None)
    x, y = centre(f)
    hands._show(f, "click", step.title)
    end = axtable.frame_of(str(to)) if to else None
    x2, y2 = centre(end) if end else (x + float(step.get("dx") or 0), y + float(step.get("dy") or 0))
    where = to or f"{int(x2)},{int(y2)}"
    if run.dry:
        return run.next(f"would drag {target} to {where}")
    hands.barrier()
    run.input.drag(x, y, x2, y2, step.get("mods") or ())
    run.log.append(f"dragged {target} to {where}")
    hands._hid()
    return None


def _needs_a_place(run: ActRun, step: Step) -> str:
    return run.stop(f"{step.do} needs an element id from see, or x, y pixels from look")


def focus(run: ActRun, step: Step) -> str | None:
    """Give a control the keyboard focus."""
    run.hands.barrier()
    if run.dry:
        return run.next(f"would focus {step.target}")
    run.log.append(f"focused {step.target}") if axact.focus(step.target) else run.miss(f"could not focus {step.target}")
    return None


def menu(run: ActRun, step: Step) -> str | None:
    """Open a control's context menu."""
    run.hands.barrier()
    if run.dry:
        return run.next(f"would open the menu of {step.target}")
    run.log.append("menu opened") if axact.show_menu(step.target) else run.miss(f"no menu on {step.target}")
    return None


def scroll(run: ActRun, step: Step) -> str | None:
    """Scroll the page in a browser, the list around a control, or what is in front."""
    target, direction, amount = step.target, step.get("direction", "down"), int(step.get("amount") or 3)
    if run.dry:
        return run.next(f"would scroll {direction}")
    if not target and webpage.in_front() and webpage.web_js_allowed():
        run.log.extend(webpage.web_act([{"do": "scroll", "direction": direction, "amount": amount}]))   # says if it moved
        return NEXT
    if not (target and axact.scroll_element(target, direction, amount)):
        if run.mode == "background":
            f = (axtable.frame_of(target) if target else None) or windows.window_frame(step.pid)
            if f:
                run.input.scroll(*centre(f), *act_pixels.line_scroll(direction, amount), unit="line")
        else:
            run.computer.scroll_front(direction, amount)
            run.hands._hid()
    run.log.append(f"scrolled {direction}")
    return None


# ------------------------------------------------------------------ windows and waiting
def window(run: ActRun, step: Step) -> str | None:
    """Move or resize the app's window."""
    pid = (apps.app_pid(run.app) if run.app else None) or run.work_pid or apps.front_app().get("pid")
    if run.dry:
        return run.next(f"would place the window: {step.get('how') or 'move'}")
    ok, said = windows.place(pid, str(step.get("how") or ""), step.get("x"), step.get("y"), step.get("w"),
                             step.get("h"), str(step.get("display") or ""))
    run.log.append(said) if ok else run.miss(said)
    return None


def wait(run: ActRun, step: Step) -> None:
    """Up to the time asked. After a step that changed something, it ends as soon as the screen has answered and gone
    still; a long wait (a download, a timer), or one where nothing can watch the screen, is waited out in full."""
    s = min(float(step.get("ms") or 500), actgrammar.MAX_WAIT_MS) / 1000
    if run.acted_at is not None and s <= SHORT_WAIT_S:
        run.until_still(react_s=s, cap_s=s, blind_s=s)
    else:
        run.hands._sleep(s, run.t_mark)
