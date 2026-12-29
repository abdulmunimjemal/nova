"""act() steps on web page elements (ids like "w12"). In Drive they are real keys and mouse moves on the element, as if
the user did them; what cannot be done that way, and everything in Background, is queued for the page to run itself."""
from __future__ import annotations

import time

from novakit.hands import act_keys
from novakit.hands import act_state
from novakit.hands import apps
from novakit.hands import webpage
from novakit.hands.act_state import NEXT, STOP, ActRun, Step, centre

DESCRIBED = {"click", "type", "double_click", "right_click", "drag", "key", "focus", "move", "select"}
GATED = {"click", "type", "double_click", "right_click", "key"}
MOUSE_STEPS = {"drag", "double_click", "right_click", "move"}
PAGE_FIELDS = {"do", "id", "text", "submit", "direction", "amount", "select", "strokes", "to", "to_text", "dx", "dy",
               "replace"}                                                        # what webpage.web_act understands
NO_ID_FIELDS = {"do", "keys", "text", "submit", "direction", "amount"}
FIELD_WAIT_S = 1.0     # after clicking a button to type: how long its field may take to get the focus


# ------------------------------------------------------------------ the headless bench
def bench_step(run: ActRun, step: Step) -> str:
    """A step without a page id in the bench's headless browser: only what the page or its test input can do."""
    do, bench = step.do, webpage.BENCH_INPUT
    if do == "wait":
        time.sleep(min(float(step.get("ms") or 500) / 1000, 2.0))
    elif do in ("type", "key", "insert") and not step.target and bench is not None:
        run.flush_web()
        if do == "key":
            bench.key(str(step.get("keys") or step.get("text") or ""))
            return run.next(f"pressed {step.get('keys')}")
        bench.type(act_keys.insert_text(step.get("text", "")) if do == "insert" else str(step.get("text", "")))
        if step.get("submit"):
            bench.key("return")
        return run.next("typed into the focused field" + step.and_return)
    elif do in ("scroll", "key", "type") and not step.target and "x" not in step.fields:
        run.queue_web({k: v for k, v in step.fields.items() if k in NO_ID_FIELDS})
    else:
        run.flush_web()
        return run.stop(f"{do} on {step.target or 'the screen'} is not available here; use page ids")
    return NEXT


# ------------------------------------------------------------------ steps on a page element
def page_step(run: ActRun, step: Step) -> str:
    """One step on a page element: judged by the safety gate, shown, then done live or queued for the page."""
    hands, do, target = run.hands, step.do, step.target
    if do in DESCRIBED and _judge(run, step) == STOP:
        return STOP
    if target in run.web_frames and do in ("click", "type", "focus", "select"):
        hands._show(run.web_frames[target], "type" if do == "type" else "click", step.get("label"))
    if run.dry:
        run.flush_web()
        return run.next(f"would {step.name} {target}")
    if do == "type" and (webpage.web_describe([target]).get(target) or {}).get("role") == "AXPopUpButton":
        step.update(do="select")                        # typing into a dropdown chooses an option, as a person picks one
        do = step.do = "select"
    if do == "type" and hands.web_only and webpage.BENCH_INPUT is not None:
        return _type_bench(run, step)
    if run.mode == "drive" and not hands.web_only:
        if do == "type":
            return _type_live(run, step)
        if do == "draw" and _draw_live(run, step):
            return NEXT
        if do in MOUSE_STEPS and _mouse_live(run, step):
            return NEXT
    run.clicking = False            # counted when the page runs it (flush_web)
    run.queue_web({k: v for k, v in step.fields.items() if k in PAGE_FIELDS})
    return NEXT


def opens_field(run: ActRun, step: Step) -> str | bool:
    """A type step aimed at a button or link (a search icon that opens the search field): click it as any click, wait
    for the screen, and say whether a text field has the focus now, so the text goes there, as a person would type
    after the click. False when the target is not a button or link: it is typed into as it is."""
    role = (webpage.web_describe([step.target]).get(step.target) or {}).get("role")
    if role not in ("AXButton", "AXLink"):
        return False
    if page_step(run, Step({"do": "click", "id": step.target}, "click", step.target)) == STOP:
        return STOP
    run.stepped(time.monotonic())
    run.until_still()
    end = time.monotonic() + FIELD_WAIT_S              # the field it opens can take the focus a moment later
    while not run.dry:
        if webpage.text_has_focus():
            return True
        if time.monotonic() >= end:
            break
        run.hands._sleep(0.05, run.t_mark)
    if run.dry:
        return True
    return run.stop(f"{step.target} is a {role[2:].lower()}, not a field, and clicking it put no field in focus; "
                    "read the page again")


def _judge(run: ActRun, step: Step) -> str | None:
    """The safety gate, on what the page says the element is (never the model's word)."""
    hands, to = run.hands, str(step.get("to") or "")
    described = webpage.web_describe([step.target, to])
    el = described.get(step.target) or {"role": "AXGroup", "title": step.get("label", "")}
    if el.get("disabled") and step.do not in ("focus", "move"):
        run.flush_web()
        return run.stop(f"refused: {step.target} is disabled")
    if step.do == "drag":
        hands._check("drag", step.fields, described.get(to) or {"role": "AXGroup", "title": str(step.get("to_text") or "")})
    elif step.do in GATED:
        hands._check(step.do, step.fields, el)
    return None


def _focus(run: ActRun, step: Step) -> bool:
    """The page focuses the exact field, its old text selected unless replace is off. Logs why when it cannot."""
    said = webpage.web_act([{"do": "focus", "id": step.target, "select": bool(step.get("replace", True))}])
    if said and str(said[-1]).startswith("focused"):
        return True
    run.log.extend(said or [f"could not focus {step.target}"])
    return False


def _type_bench(run: ActRun, step: Step) -> str:
    run.flush_web()
    if not _focus(run, step):
        return STOP
    webpage.BENCH_INPUT.type(str(step.get("text", "")))
    if step.get("submit"):
        webpage.BENCH_INPUT.key("return")
    return run.next(f"typed into {step.target}" + step.and_return)


def _chrome_to_front(run: ActRun):
    pid = apps.app_pid(webpage.CHROME)
    run.hands.front(pid)
    run.expect_pid = pid or run.expect_pid


def _type_live(run: ActRun, step: Step) -> str:
    """Live: the page focuses the exact field (old text selected and checked), then real keystrokes, like the user
    typing."""
    target, text, replace = step.target, str(step.get("text", "")), bool(step.get("replace", True))
    run.flush_web()
    run.hands.barrier()
    if not _focus(run, step):
        return STOP
    _chrome_to_front(run)
    act_keys.type_live(run, text)
    run.hands._hid()

    def read():
        return webpage.web_value(target)
    run.typed.append((target, text, replace, read))
    ok, shown = act_state.wait_typed(read, text, replace)
    if not ok:
        return run.stop(f"{target} shows {shown[:60]!r} instead of what I typed; fix it before going on")
    if step.get("submit"):
        act_keys.return_key(run)
    return run.next(f"typed into {target}" + step.and_return)


def _draw_live(run: ActRun, step: Step) -> bool:
    """Live: real mouse strokes over the element (canvases ignore untrusted page events). False: the page draws."""
    hands, target = run.hands, step.target
    f = webpage.web_frames([target]).get(target)
    strokes = [st for st in (step.get("strokes") or []) if isinstance(st, (list, tuple)) and st]
    if not f or not strokes:
        return False
    run.flush_web()
    hands.barrier()
    _chrome_to_front(run)
    hands._show(f, "click", step.get("label"))
    for stroke in strokes:
        pts = [(f["x"] + float(p[0]) * f["w"], f["y"] + float(p[1]) * f["h"]) for p in stroke
               if isinstance(p, (list, tuple)) and len(p) == 2]
        if pts:
            _draw_stroke(run.input, pts)
    hands._hid()
    run.log.append(f"drew {len(strokes)} stroke{'s' if len(strokes) != 1 else ''} on {target}")
    return True


def _draw_stroke(inp, pts: list):
    """Press at the first point, 8 small moves to each next one, let go."""
    inp.move(*pts[0])
    inp.hold_mouse()
    try:
        for (x1, y1), (x2, y2) in zip(pts, pts[1:] or pts):
            for k in range(1, 9):
                inp.move(x1 + (x2 - x1) * k / 8, y1 + (y2 - y1) * k / 8)
                time.sleep(0.004)
    finally:
        inp.release_mouse()


def _mouse_live(run: ActRun, step: Step) -> bool:
    """Live: real mouse input at the element (trusted; Chrome's own menu on right click). False: the page does it."""
    hands, inp, do, target = run.hands, run.input, step.do, step.target
    if do == "drag" and step.get("to_text") and not step.get("to"):
        to_id = webpage.find_text(str(step.get("to_text"))).get("id", "")
        if to_id:
            step.update(to=to_id)
    to = str(step.get("to") or "")
    frames = webpage.web_frames([target, to])
    a, b = frames.get(target), frames.get(to)
    if not a or (do == "drag" and not b and step.get("dx") is None and step.get("dy") is None):
        return False
    run.flush_web()
    hands.barrier()
    _chrome_to_front(run)
    x, y = centre(a)
    hands._show(a, "click", step.get("label"))
    mods = step.get("mods") or ()
    if do == "drag":
        x2, y2 = centre(b) if b else (x + float(step.get("dx") or 0), y + float(step.get("dy") or 0))
        inp.drag(x, y, x2, y2, mods)
        run.log.append(f"dragged {target} to {step.get('to') or 'the spot'}")
    elif do == "move":
        inp.move(x, y)
        run.log.append(f"pointer over {target}")
    else:
        hands.clicked_at = time.monotonic()
        inp.click(x, y, "right" if do == "right_click" else "left", 2 if do == "double_click" else 1, mods)
        run.log.append(f"{do.replace('_', '-')}ed {target}")
    hands._hid()
    return True
