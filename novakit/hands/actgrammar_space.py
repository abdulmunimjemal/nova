"""Where a step points: grid and pixel spaces, and turning a step's points into screen pixels."""
from __future__ import annotations

import json
import re
from novakit.hands.actgrammar import GRID, normalize


POSITION_STEPS = {"click", "double_click", "right_click", "middle_click", "triple_click", "drag", "move", "scroll",
                  "hold_mouse", "tap"}


def uses_position(steps) -> bool:
    """Do these steps (as the model sent them: dicts, lines or a JSON string) act at a screen position?"""
    try:
        got, _ = normalize(steps or [])
    except Exception:
        return False
    return any(s.get("do") == "click_xy" or ("x" in s and s.get("do") in POSITION_STEPS) for s in got)


# ------------------------------------------------------------------ coordinate grid
PIXELS, NORM1000 = "pixels", "norm1000"


def model_space(model: str) -> str:
    """Freefall commands.model_space: Gemini and Qwen3-VL write on a 0-1000 grid, others pixels."""
    model = str(model or "").lower()
    name = model.rsplit("/", 1)[-1]
    if re.match(r"qwen3-vl(?:$|[:-])", name):
        return NORM1000
    return NORM1000 if "gemini" in model else PIXELS


def coordinate_space(setting: str, model: str) -> str:
    s = str(setting or "auto").lower()
    if s in (PIXELS, NORM1000):
        return s
    return model_space(model)


def grid_to_px(v: float, size: int) -> int:
    v = max(0, min(GRID - 1, float(v)))
    return max(0, min(size - 1, int(v / GRID * size)))


def grid_len_to_px(v: float, size: int) -> int:
    return max(1, round(max(0, min(GRID, float(v))) / GRID * size))


def step_to_pixels(step: dict, width: int, height: int) -> dict:
    """A step written on the 0-1000 grid -> image pixels (points and sizes; scroll amounts stay)."""
    s = dict(step)
    for kx, ky in (("x", "y"), ("x2", "y2")):
        if kx in s and ky in s:
            s[kx], s[ky] = grid_to_px(s[kx], width), grid_to_px(s[ky], height)
    if "w" in s and "h" in s and s.get("do") in ("copy", "inspect"):
        s["w"], s["h"] = grid_len_to_px(s["w"], width), grid_len_to_px(s["h"], height)
    return s


def with_then(inp: dict) -> dict:
    """An act call's steps and its then steps (the steps on the screens the first ones bring up) as one list, in
    order. The call as it was when it has no then, or when either list is not a list."""
    if not isinstance(inp, dict) or not inp.get("then"):
        return inp
    steps, then = inp.get("steps"), inp.get("then")
    for name, v in (("steps", steps), ("then", then)):
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                return inp
            steps, then = (v, then) if name == "steps" else (steps, v)
    if not isinstance(steps, list) or not isinstance(then, list):
        return inp
    return {**{k: v for k, v in inp.items() if k != "then"}, "steps": steps + then}
