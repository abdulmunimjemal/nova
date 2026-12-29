"""Pointer lane: a grounding model does the mouse work for one short instruction.

Ported from Freefall src/freefall/point/ (dexter.py, gestures.py, wire.py) and its ProviderGrounder.

The model writes `point "Click the Apply button"` (the `point` tool, or a line from an MCP client). The
configured grounder turns it into command lines (move, click, double, drag, scroll), read with the hands'
line grammar (actgrammar), and every line goes through Nova's safety gate like any other action.

Grounders (setting pointer.grounder):
    off      the default: no pointer lane
    dexter   a dexter-server (protocol 106) at pointer.url, streaming frames at its control rate
    model    one vision model (pointer.model "vendor:model"), asked for one `click X Y` line on a fresh screenshot

Freefall's numbers are kept: 20 s per instruction, 2 presses and 10 scrolls at most, JPEG quality 50,
warm-up 240 s, step and open timeouts 10 s, lit threshold 24.

Privacy: frames go to the grounder only while an instruction runs. ws:// to another host is refused (frames
would cross the network unencrypted) unless pointer.allow_cleartext is on. An optional guard box
(pointer.guard_box "x0,y0,x1,y1") refuses any frame lit outside it before it leaves Nova. A dexter key never
goes in the URL: it comes from providers.keys.api_key("dexter") (NOVA_DEXTER_KEY or the Keychain).
"""
from __future__ import annotations

import base64
import time
from typing import Any, Callable

from novakit.brain import providers
from novakit.brain.providers import keys as provider_keys
from novakit.hands import actgrammar
from novakit.hands import actgrammar_space as AGS
from novakit.settings import registry
from novakit.hands.pointer_wire import PointerError
from novakit.hands.pointer_lane import PRESSES, line_to_action, parse_line
from novakit.hands.pointer_frames import Frame, QuartzImages, ScreenFrames, make_guard, parse_box
from novakit.hands.pointer_dexter import (
    DexterPointer,
    MAX_PRESSES,
    MAX_SECONDS,
    PointResult,
    check_url,
    pointer_url,
)

NEEDS_YES = "needs a spoken yes"


# ------------------------------------------------------------------ one vision model as the grounder
# how to press -> (the command, what comes after the point)
HOW = {"click": ("click", ""), "double": ("double", ""), "right": ("click", " right"), "move": ("move", "")}


class ModelGrounder:
    """Ask one vision model for a `click X Y` line on the newest frame (Freefall ProviderGrounder).
    client_fn() returns an Anthropic-compatible client (providers.get_client). The coordinate space is the
    hands' own choice for that model (AGS.model_space)."""
    name = "model"

    def __init__(self, spec: str, client_fn: Callable[[], Any]):
        if ":" not in spec:
            raise PointerError("pointer.model must be vendor:model, for example openrouter:google/gemini-3.1-flash-lite")
        self.model = spec.split(":", 1)[1]
        self.client_fn = client_fn
        self.grid = AGS.model_space(self.model) == AGS.NORM1000

    def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        g = actgrammar.GRID
        units = (f"on a 0-{g} grid (0 0 top-left, {g} {g} bottom-right)" if self.grid
                 else f"in screenshot pixels (the screenshot is {frame.width}x{frame.height})")
        prompt = (f"Click the center of: {target}.\n"
                  f'Reply with exactly one line `click X Y` {units}, or `say "not found"` if it is not visible.')
        resp = self.client_fn().messages.create(
            model=self.model, max_tokens=200,
            system="You are a GUI grounding model. Output one command line only.",
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.standard_b64encode(frame.jpeg).decode()}},
                {"type": "text", "text": prompt}]}])
        text = "".join(getattr(b, "text", "") or "" for b in getattr(resp, "content", []) or []
                       if getattr(b, "type", "") == "text")
        for line in text.splitlines():
            try:
                verb, a = parse_line(line)
            except ValueError:
                continue
            if verb not in ("click", "move") or "x" not in a:
                continue
            x, y = a["x"], a["y"]
            if self.grid:
                x, y = AGS.grid_to_px(x, frame.width), AGS.grid_to_px(y, frame.height)
            x, y = round(x), round(y)
            if 0 <= x < frame.width and 0 <= y < frame.height:
                return x, y
        return None

    def point(self, instruction: str, *, frames, dispatch: Callable[[str], bool],
              should_stop: Callable[[], bool] = lambda: False, stop_after_press: bool = False,
              how: str = "click") -> PointResult:
        """One instruction, one press, done the way `how` says (HOW)."""
        t0 = time.perf_counter()
        frame = frames.newest()
        if frame is None:
            return PointResult("error", "no frame")
        try:
            pt = self.locate(instruction, frame)
        except Exception as exc:
            return PointResult("error", f"grounding model: {type(exc).__name__}")
        res = PointResult("not found", setup_ms=(time.perf_counter() - t0) * 1000)
        if pt is None:
            return res
        if should_stop():
            return PointResult("stopped", "interrupted")
        verb, after = HOW.get(how, HOW["click"])
        line = f"{verb} {pt[0]} {pt[1]}{after}"
        res.lines = [line]
        ok = dispatch(line)
        res.first_press_ms = (time.perf_counter() - t0) * 1000 if verb in PRESSES else None
        if not ok:
            res.status, res.detail = "stopped", f"command not run: {line}"
        else:
            res.status = "pressed" if stop_after_press else "done"
        return res


# ------------------------------------------------------------------ settings -> pointer
def from_settings(cfg: dict, client_fn: Callable[[str], Any] | None = None, key_fn=None, images=None):
    """The configured pointer, or None when pointer.grounder is off. cfg is Settings.get().
    client_fn(spec) -> Anthropic-compatible client for a "vendor:model" spec."""
    p = (cfg or {}).get("pointer") or {}
    g = str(p.get("grounder") or "off").lower()
    if g in ("", "off", "none"):
        return None
    if g == "dexter":
        images = images or QuartzImages()
        return DexterPointer(pointer_url(str(p.get("url") or ""), bool(p.get("allow_cleartext"))),
                             key=(key_fn or provider_keys.api_key)("dexter"),
                             max_seconds=float(p.get("max_seconds") or MAX_SECONDS),
                             max_presses=int(p.get("max_presses") or MAX_PRESSES),
                             guard=make_guard(parse_box(str(p.get("guard_box") or "")), images), images=images)
    if g == "model":
        spec = str(p.get("model") or "")
        if client_fn is None:
            def client_fn(s):
                vendor, _, model = s.partition(":")
                return providers.get_client(vendor, model=model)
        return ModelGrounder(spec, lambda: client_fn(spec))
    raise PointerError(f"unknown pointer.grounder {g!r} (use off, dexter or model)")


# ------------------------------------------------------------------ Nova wiring
POINT_TOOL = {
    "name": "point",
    "description": ("Hand one short mouse step, like 'Click the Apply button' or 'Double click the report icon', to "
                    "the pointer lane: a grounding model finds it on screen and Nova clicks it through the same "
                    "safety check as act. For things see cannot list (drawn content, remote desktops, images). "
                    "Prefer see and act when the element has an id. This acts: to only show the user a place, use a draw "
                    "point line instead. Refused in guide mode."),
    "strict": False,
    "eager_input_streaming": True,
    "input_schema": {"type": "object", "properties": {"instruction": {"type": "string"},
                                                      "how": {"type": "string", "enum": ["click", "double", "right", "move"]}},
                     "required": ["instruction"], "additionalProperties": False},
}


def gated_dispatch(computer, ctx_fn=None, *, dry_run: bool = False, log: list | None = None,
                   should_stop: Callable[[], bool] = lambda: False) -> Callable[[str], bool]:
    """A dispatch(line) -> bool that runs each line through computer.run, whose safety gate checks it.
    A step the gate wants a spoken yes for is not run: the lane stops (an MCP client or a grounder can
    never approve). dry_run: lines are only recorded."""
    out = log if log is not None else []

    def dispatch(line: str) -> bool:
        if should_stop():
            out.append(f"stopped before {line}")
            return False
        try:
            act = line_to_action(line)
        except ValueError as exc:
            out.append(f"refused {line!r}: {exc}")
            return False
        if act is None:
            out.append(f"skipped {line}")
            return True
        if dry_run:
            out.append(f"would run: {line}")
            return True
        name, inp = act
        try:
            computer.run(name, inp, ctx_fn=(lambda: ctx_fn(name, inp)) if ctx_fn else None)
        except Exception as exc:
            needs = type(exc).__name__ == "NeedsApproval"
            out.append(f"{NEEDS_YES if needs else 'refused'}: {line} ({exc})")
            return False
        out.append(f"ran: {line}")
        return True
    return dispatch


def run_point(brain, instruction: str, *, dry_run: bool = False, settings_dict: dict | None = None,
              pointer=None, frames=None, should_stop=None, how: str = "click") -> tuple[PointResult, list[str]]:
    """Run one pointer instruction on Nova's main display through the gate. Returns (result, log)."""
    cfg = settings_dict if settings_dict is not None else brain.settings.get()
    p = pointer if pointer is not None else from_settings(cfg)
    if p is None:
        return PointResult("error", "the pointer lane is off (set pointer.grounder to dexter or model)"), []
    interrupt = getattr(getattr(brain, "nova", None), "interrupt", None)
    stop = should_stop or (lambda: bool(interrupt is not None and interrupt.is_set()))
    log: list[str] = []
    frames = frames or ScreenFrames(brain.computer.screenshot, getattr(p, "images", None))
    dispatch = gated_dispatch(brain.computer, getattr(brain, "action_context", None), dry_run=dry_run, log=log,
                              should_stop=stop)
    res = p.point(instruction, frames=frames, dispatch=dispatch, should_stop=stop, stop_after_press=dry_run, how=how)
    return res, log


def run_point_tool(brain, inp: dict, user_name: str = "the user") -> str:
    """Handler for the `point` tool. Same user-turn rule as act."""
    instruction = str((inp or {}).get("instruction") or "").strip()
    if not instruction:
        return "point needs an instruction, like 'Click the Apply button'."
    try:
        res, log = run_point(brain, instruction, how=str(inp.get("how") or "click"))
    except PointerError as exc:
        return f"The pointer lane is not set up: {exc}"
    tail = "; ".join(log[-6:])
    if any(x.startswith(NEEDS_YES) for x in log):
        return (f"Stopped: that click {NEEDS_YES} from {user_name}. Use see and act on the element instead, "
                f"which can ask. {tail}")
    return f"{res.summary()}. {tail}".strip()


def _url_setting(key: str, value, current: dict | None = None):
    """pointer.url: empty, or a dexter-server address (ws:// or wss://, the /ws path, no user or password)."""
    s = str(value).strip()
    try:
        if s:
            check_url(s)
    except ValueError as e:
        return None, f"pointer.url: {e}"
    return s, None


registry.register(registry.SettingSpec("pointer.url", _url_setting, owner=__name__))
