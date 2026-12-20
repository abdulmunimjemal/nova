"""act() steps that use the keyboard, and holding keys or the mouse button: type, insert, paste_text, key, hold, release,
hold_mouse, release_mouse. Drive sends real keystrokes; Background writes through Accessibility, or sends the keys to
that one app."""
from __future__ import annotations

import inspect
import time
import unicodedata

from novakit.hands import act_state
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axact
from novakit.hands import axpost
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import clipboard
from novakit.hands import keynames
from novakit.hands.act_state import ActRun, Step

PASTE_SETTLE_S = 0.8   # the app reads the clipboard after cmd+v arrives; then the user's copy is put back
PASSWORD_FIELD = "refused: that is a password field; ask the user to type it"


def insert_text(text) -> str:
    """What insert types (Freefall session.insert_text): one line, Unicode control and format characters
    (bidi overrides, zero-width marks, escapes) removed, whitespace collapsed."""
    words = str(text or "").split()
    clean = ("".join(ch for ch in w if unicodedata.category(ch) not in ("Cc", "Cf")) for w in words)
    return " ".join(w for w in clean if w)


# ------------------------------------------------------------------ typing
def type_text(run: ActRun, step: Step) -> str | None:
    """type and insert: into a field by id, or wherever the focus is. type replaces the old text, insert adds."""
    hands, do, target = run.hands, step.do, step.target
    text = insert_text(step.get("text", "")) if do == "insert" else str(step.get("text", ""))
    if do == "insert" and not text:
        return run.stop("nothing to insert")
    if ax.secure_input_on() or (step.el or {}).get("secure"):
        return run.stop(PASSWORD_FIELD)
    hands._check("type", {**step.fields, "text": text}, step.el)
    replace = bool(step.get("replace", True)) and do == "type"
    if replace and apps.TERMINALS.search(_typed_into(target)):
        replace = False      # a terminal's text area holds the whole session: the command ends it
    hands._show(axtable.frame_of(target) if target else None, "type")
    where = target or "the focused field"
    if run.dry:
        return run.next(f"would type {len(text)} characters into {where}"
                        + (" and press return" if step.get("submit") else ""))
    why = _type_background(run, step, text, replace) if run.mode == "background" else _type_drive(run, step, text, replace)
    if why:
        return run.stop(why)
    if target and step.found:
        el = step.found[0]

        def read():
            return ax.attr(el, "AXValue")
        run.typed.append((target, text, replace, read))
        ok, shown = act_state.wait_typed(read, text, replace)
        if not ok:
            return run.stop(f"{target} shows {shown[:60]!r} instead of what I typed; fix it before going on")
    if step.get("submit"):
        if run.mode == "background":
            why = _key_background(step.pid, "return")
            if why:
                return run.stop(why)
        else:
            return_key(run)
    run.log.append(f"typed into {where}" + step.and_return)
    return None


def _typed_into(target: str) -> str:
    """The name of the app the text goes to."""
    if target.startswith("e"):
        return apps.app_name(axtable.id_pid(target))
    return str(apps.front_app().get("name") or "")


def _type_drive(run: ActRun, step: Step, text: str, replace: bool) -> str | None:
    """Put the cursor in the field, select its old text, then type like the user would. Returns why it failed."""
    hands = run.hands
    if step.target:
        hands.barrier()
        if not hands.focus_field(step.target):
            return f"could not put the cursor in {step.target}"
        if replace:
            why = _select_all_checked(run, step.found)
            if why:
                return why
    type_live(run, text)
    hands._hid()
    return None


def type_live(run: ActRun, text: str):
    """Drive typing: real keystrokes, stopped between chunks if the user takes over."""
    if not run.input.held.empty:
        run.input.type(text)            # held modifiers apply (Freefall: held flags on later lines)
    elif "check" in inspect.signature(run.computer.type_text).parameters:
        run.computer.type_text(text, check=run.hands._checker(run.t_mark))
    else:
        run.computer.type_text(text)


def return_key(run: ActRun):
    """The Return after typing: checked for a takeover first, so it never fires over the user."""
    run.hands._checker(run.t_mark)()
    _press(run, "return")
    run.hands._hid()


def _press(run: ActRun, combo: str):
    if run.input.held.empty:
        run.computer.key(combo)
    else:
        run.input.press(combo)


def _select_all_checked(run: ActRun, found) -> str | None:
    """Drive: cmd+a, then check through AX that the whole old text really is selected (Freefall
    Executor.selectAll). Unverifiable fields (no selection attribute) fall back to the read-back
    after typing; a field that reports a different selection is not typed into."""
    _press(run, "cmd+a")
    if not found:
        return None
    el = found[0]
    if axact.selected_range(el) is None:
        return None              # the field does not report a selection: the read-back after typing checks it
    want = len(ax.as_text(ax.attr(el, "AXValue")).encode("utf-16-le")) // 2
    for _ in range(15):
        if axact.selected_range(el) == (0, want):
            return None
        time.sleep(0.01)
    if axact.select_all(el) is not None:
        return None
    return "could not select the old text in that field, so I typed nothing (selection_unverified)"


def _type_background(run: ActRun, step: Step, text: str, replace: bool) -> str | None:
    """Background typing (Executor.background/typeIntoElement): AX focus, a verified select-all and an
    in-place replacement, else AX insert at the caret, else Unicode key events to the app only.
    Returns why it failed, or None."""
    target, found, pid = step.target, step.found, step.pid
    selection, run.selection = run.selection, None      # a select-all just before this step, used once
    if selection is not None:
        if found and not ax.A.CFEqual(selection["el"], found[0]):
            return "the selected text is in another field than the one to type into (stale_target); nothing typed"
        via = axact.replace_selection(selection, text)
        return None if via else f"could not replace the selected text ({ax.last_error}); nothing was typed"
    el = found[0] if found else (ax.attr(ax.app_element(pid), "AXFocusedUIElement") if pid else None)
    if target and not axact.focus(target):
        return f"could not focus {target} in the background"
    if el is not None and replace:
        sel = axact.select_all(el)
        if sel is not None:
            via = axact.replace_selection(sel, text)
            return None if via else f"could not replace the text ({ax.last_error}); nothing was typed"
        if ax.as_text(ax.attr(el, "AXValue")):          # an empty field needs no selection
            return f"could not select the old text ({ax.last_error}); nothing was typed"
    if el is not None and "\n" not in text and axact.insert(el, text) is not None:
        return None
    r = axpost.background_type(pid, text) if pid else {"ok": False, "error": "no app to type into"}
    return None if r.get("ok") else f"could not type in the background: {r.get('error')}"


def paste_text(run: ActRun, step: Step) -> str | None:
    """Text in through the clipboard, at the focus: judged as typing those words; what the user had copied comes back
    after."""
    text = str(step.get("text") or "")
    if not text:
        return run.stop("nothing to paste")
    if ax.secure_input_on():
        return run.stop(PASSWORD_FIELD)
    run.hands._check("type", {**step.fields, "text": " ".join(text.split())}, step.el)
    if run.dry:
        return run.next(f"would paste {len(text)} characters")
    before = clipboard.get_text()
    if not clipboard.set_text(text):
        return run.stop("could not put the text on the clipboard")
    if run.mode == "background":
        why = _key_background(step.pid, "cmd+v", run.input)
        if why:
            return run.stop(why)
    else:
        run.computer.key("cmd+v")
    time.sleep(PASTE_SETTLE_S)
    if before is not None:
        clipboard.set_text(before)
    run.hands._hid()
    run.log.append(f"pasted {text.count(chr(10)) + 1} rows")
    return None


# ------------------------------------------------------------------ keys
def key(run: ActRun, step: Step) -> str | None:
    """A key or shortcut, repeated or held for a while if asked."""
    keys = str(step.get("keys") or step.get("text") or "")
    parsed = keynames.parse_combo(keys)
    if parsed is None:
        return run.stop(f"unknown key {keys!r}")
    inp = run.input
    chord = "+".join(dict.fromkeys(inp.held.keys + parsed))   # held keys count as a chord
    run.hands._check("key", {**step.fields, "keys": chord}, None)
    repeat = max(1, min(int(step.get("repeat") or 1), 20))
    hold_s = min(float(step.get("hold") or 0), 5.0)
    if run.dry:
        return run.next(f"would press {chord}")
    if run.mode == "background":
        if axact.is_select_all(keys) and inp.held.empty:
            return _select_all_background(run, step.pid)
        for _ in range(repeat):
            why = _key_background(step.pid, keys, inp)
            if why:
                return run.stop(why)
    elif inp.held.empty and not hold_s:
        run.computer.key(keys, repeat)
    else:
        inp.press(keys, repeat, int(hold_s * 1000))
    run.hands._hid()
    run.log.append(f"pressed {chord}")
    return None


def _select_all_background(run: ActRun, pid) -> str:
    """cmd+a in Background: a background app can ignore the key, so it is done and checked through Accessibility."""
    field = ax.attr(ax.app_element(pid), "AXFocusedUIElement") if pid else None
    run.selection = axact.select_all(field) if field is not None else None
    if run.selection is None:
        return run.stop(f"could not select the text ({ax.last_error or 'selection_unverified'})")
    return run.next("selected all the text (checked)")


def _key_background(pid, keys: str, inp=None) -> str | None:
    """Return and Escape as the focused element's AXConfirm / AXCancel when it has them (Freefall
    Executor.axPress), else the key to the app only. Returns why it failed, or None."""
    if not pid:
        return "no app to send the key to"
    if (inp is None or inp.held.empty) and axact.confirm_or_cancel(pid, keys):
        return None
    if inp is None:
        r = axpost.background_key(pid, keys)
        return None if r.get("ok") else f"could not press {keys}: {r.get('error')}"
    inp.press(keys)
    return None


# ------------------------------------------------------------------ holding
def _key_name(step: Step, default: str = "") -> str:
    return str(step.get("key") or step.get("keys") or default)


def hold(run: ActRun, step: Step) -> str | None:
    """Keep a key down for the steps after this one."""
    k = keynames.normalize_key(_key_name(step))
    if k is None:
        return run.stop(f"unknown key {step.get('key')!r}")
    run.hands._check("hold", {**step.fields, "keys": "+".join(dict.fromkeys(run.input.held.keys + [k]))}, None)
    if run.dry:
        return run.next(f"would hold {k}")
    run.input.hold(k)
    run.hands._hid()
    run.log.append(f"holding {k}")
    return None


def release(run: ActRun, step: Step) -> str | None:
    """Let go of one held key, or of everything."""
    k = _key_name(step, "all").lower()
    k = "all" if k == "all" else keynames.normalize_key(k)
    if k is None:
        return run.stop(f"unknown key {step.get('key')!r}")
    if not run.dry:
        run.input.release(k)
    run.log.append(f"released {k}")
    return None


def hold_mouse(run: ActRun, step: Step) -> None:
    """Press the mouse button where the pointer is and keep it down."""
    button = str(step.get("button") or "left")
    run.hands._check("hold_mouse", step.fields, None)
    if not run.dry:
        run.input.hold_mouse(button)
    run.log.append(f"holding the {button} mouse button")


def release_mouse(run: ActRun, step: Step) -> None:
    """Let go of the mouse button: judged on what is under the pointer, where the drop lands."""
    try:
        here = run.input.last_point or run.hands._pointer()
        under = axread.element_at(*here) if here else None
    except Exception:
        under = None
    run.hands._check("release_mouse", step.fields, under)
    if not run.dry:
        run.input.release_mouse()
    run.log.append("released the mouse button")
