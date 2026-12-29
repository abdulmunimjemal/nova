"""Connects Nova's hands (fasthands.FastHands) to the rest of Nova, so the Brain only calls wire(brain).

- the hands settings (novakit/settings hands.*) are applied before every act;
- pixel steps measure on the Computer whose look image the model saw;
- the kill switch (Esc twice in 1 s) runs for the whole of Nova and stops it like the stop shortcut;
- Esc once silences Nova's speech (setting hands.esc_silences_speech);
Reads key state only; never posts input.
"""
from __future__ import annotations

import threading
from novakit.hands import actgrammar_space as AGS
from novakit.hands import appnames
from novakit.hands import takeover

_lock = threading.Lock()


def _cfg(brain) -> dict:
    try:
        return dict(brain.settings.get().get("hands") or {})
    except Exception:
        return {}


def _model_name(brain) -> str:
    try:
        real = getattr(brain, "model_override", None) or brain.model_in_use()          # the provider's model, not the --model default
        if isinstance(real, str) and real:
            return real
    except Exception:
        pass
    for path in (("args", "model"), ("nova", "args", "model"), ("model",)):
        obj = brain
        try:
            for p in path:
                obj = getattr(obj, p)
        except AttributeError:
            continue
        if isinstance(obj, str) and obj:
            return obj
    return ""


def _stop(brain):
    nova = getattr(brain, "nova", None)
    fn = getattr(nova, "_hotkey_stop", None)
    if fn is not None:
        fn()                     # exactly like the stop shortcut: interrupt, flush speech, stop the task
        return
    ev = getattr(nova, "interrupt", None)
    if ev is not None:
        ev.set()


def _said_stop(brain) -> bool:
    """A stop was said (or the stop shortcut used) and no new request has begun since: the interrupt is set."""
    ev = getattr(getattr(brain, "nova", None), "interrupt", None)
    return bool(ev is not None and ev.is_set())


def _silence(brain):
    nova = getattr(brain, "nova", None)
    audio = getattr(nova, "audio", None)
    try:
        if audio is not None and getattr(nova, "busy", True):
            audio.flush()
    except Exception:
        pass


def wire(brain) -> None:
    """Idempotent: the first call starts the kill switch and hooks; every call refreshes the settings."""
    fast = getattr(brain, "fast", None)
    if fast is None:
        return
    cfg = _cfg(brain)
    fast.configure(cfg)
    fast.screen = getattr(brain, "computer", None) or fast.screen
    fast.model_name = _model_name(brain)
    fast.task_key = getattr(brain, "user_turns", None)
    fast.voice_stopped = lambda: _said_stop(brain)
    fast.chooser = getattr(getattr(brain, "nova", None), "decider", None)    # the local model, for react's choices
    with _lock:
        if getattr(brain, "_hands_wired", False):
            return
        brain._hands_wired = True
    try:                         # the first scan of translated app names takes about a second
        threading.Thread(target=appnames.installed, args=("nova warm up",), daemon=True).start()
    except Exception:
        pass
    w = fast.start_watch(enabled=bool(cfg.get("esc_twice_stops", True)))
    if w is not None:
        fast.on_kill.append(lambda: _stop(brain))
        fast.on_escape.append(lambda: _silence(brain))


def after_look(brain) -> str:
    """The look tool took a screenshot: pixel steps measure on it from now. Returns a note on where the
    pointer is in that image (Freefall gives the pointer position every turn), or ""."""
    wire(brain)
    fast = brain.fast
    fast.note_look()
    try:
        p = takeover.pointer()
        c = brain.computer
        if not p:
            return ""
        x, y = _to_pixels(c, p)
        w, h = c.size
        if 0 <= x < w and 0 <= y < h:
            return f" The pointer is at {x},{y}."
    except Exception:
        pass
    return ""


def _to_pixels(c, p) -> tuple[int, int]:
    d = c.display
    return int(round((p[0] - d["x"]) * c.scale)), int(round((p[1] - d["y"]) * c.scale))


def run_tool(brain, name: str, inp: dict):
    """hover, inspect and copy_region. hover and copy_region run as act steps (same gate, takeover and
    approvals); inspect only reads the screen."""
    wire(brain)
    if name == "inspect":
        try:
            s = {"do": "inspect", "x": float(inp["x"]), "y": float(inp["y"]), "w": float(inp["w"]), "h": float(inp["h"])}
        except (KeyError, TypeError, ValueError):
            return "inspect needs x, y, w, h in pixels of the last look image."
        fast = brain.fast
        if AGS.coordinate_space(fast.coord_space, fast.model_name) == AGS.NORM1000:
            w, h = brain.computer.size
            s = AGS.step_to_pixels(s, w, h)
        if s["w"] <= 0 or s["h"] <= 0:
            return "inspect needs a positive width and height."
        text, img = fast.inspect(s["x"], s["y"], s["w"], s["h"])
        return [{"type": "text", "text": text}, img] if img else text
    if name == "hover":
        step = {"do": "move"}
        if inp.get("id"):
            step["id"] = str(inp["id"])
        elif inp.get("x") is not None and inp.get("y") is not None:
            step.update(x=inp["x"], y=inp["y"])
        else:
            return "hover needs an id from see, or x, y pixels of the last look image."
        return brain.run_act({"steps": [step], "app": str(inp.get("app") or "")})
    if name == "copy_region":
        step = {"do": "copy"}
        for k in ("x", "y", "w", "h"):
            if inp.get(k) is None:
                return "copy_region needs x, y, w, h in pixels of the last look image."
            step[k] = inp[k]
        return brain.run_act({"steps": [step]})
    return f"unknown tool {name}"
