"""The companion's commands, checked: clean_message turns one JSON object from stdin into a clean dict, or None to
ignore it. The commands themselves are listed in companion.py. No AppKit here."""
from __future__ import annotations

import math
import re

from novakit.safety import drawing as drawing_rules
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC

LABEL_MAX = 60
MAX_SECONDS = 30.0

SHAPES = ("box", "highlight", "circle", "ellipse", "line", "arrow", "stroke", "step", "label", "card", "text",
          "pen", "marker", "answer")
NUMS = {"box": (4,), "highlight": (4,), "ellipse": (4,), "circle": (3,), "line": (4,), "arrow": (4,),
        "step": (0, 2), "label": (0, 2), "card": (0, 2), "text": (2,), "answer": (0, 2)}
TEXT_MAX = {"card": 600, "answer": 4000}
_NAME = re.compile(r"[A-Za-z0-9_-]{1,24}")
_ICON = re.compile(r"[a-z0-9.]{1,48}")


# ---- single values ------------------------------------------------------------------------------------
def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    if v != v or v in (float("inf"), float("-inf")) or abs(v) > 1e6:
        return None
    return v


def _nums(obj, *keys):
    """The numbers under these keys, or None when one of them is missing or not a number."""
    vals = [_num(obj.get(k)) for k in keys]
    return None if None in vals else vals


def _label(v):
    if v is None:
        return None
    s = " ".join(str(v).split())[:LABEL_MAX]
    return s or None


def _seconds(v, default=3.0):
    v = _num(v)
    if v is None:
        return default
    return max(0.3, min(MAX_SECONDS, v))


def _rect4(v):
    vals = _nums(v, "x", "y", "w", "h") if isinstance(v, dict) else None
    if vals is None or vals[2] <= 0 or vals[3] <= 0:
        return None
    return dict(zip(("x", "y", "w", "h"), vals))


# ---- a drawing's spec ---------------------------------------------------------------------------------
def _spec_place(spec, shape):
    """The spec's numbers and element as {"nums", "el"?}, or None when they do not fit the shape."""
    nums = spec.get("nums") or []
    if not isinstance(nums, list) or len(nums) > 2 + 2 * 64:
        return None
    nums = [_num(v) for v in nums]
    if None in nums:
        return None
    if spec.get("el") is not None:
        el = _rect4(spec["el"])
        return None if el is None else {"nums": nums, "el": el}
    if shape in ("stroke", "pen", "marker"):
        if len(nums) % 2 or len(nums) < 4:
            return None
    elif len(nums) not in NUMS[shape]:
        return None
    return {"nums": nums}


def clean_spec(spec):
    """Validate a drawing spec from the brain (it checked it already; this is belt and braces: no secret
    prompts, no system marks, no invisible colours). Returns a clean dict or None."""
    if not isinstance(spec, dict):
        return None
    shape = spec.get("shape")
    if shape not in SHAPES or not isinstance(spec.get("id"), str) or not 1 <= len(spec["id"]) <= 32:
        return None
    place = _spec_place(spec, shape)
    if place is None:
        return None
    out = {"id": spec["id"], "shape": shape, **place}
    text = spec.get("text")
    if text is not None:
        text = str(text)
        text = text.strip() if shape in ("card", "answer") else " ".join(text.split())
        if not text or len(text) > TEXT_MAX.get(shape, 120) or drawing_rules.asks_for_secret(text):
            return None
        out["text"] = drawing_rules.strip_links(text)
    elif shape in ("label", "card", "text", "answer"):
        return None
    name = spec.get("name")
    if name is not None:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            return None
        out["name"] = name
    if spec.get("color") is not None:
        if K.rgba(spec["color"]) is None:
            return None
        out["color"] = str(spec["color"]).lower()
    icon = spec.get("icon")
    if icon is not None:
        if not isinstance(icon, str) or not _ICON.fullmatch(icon) or icon in drawing_rules.REFUSED_ICONS:
            return None
        out["icon"] = icon
    for key, lo, hi in (("width", 1, 24), ("speed", 50, 4000), ("step", 1, 99)):
        if spec.get(key) is not None:
            v = _num(spec[key])
            if v is None or not lo <= v <= hi:
                return None
            out[key] = v
    for key in ("keep", "straight"):
        if spec.get(key):
            out[key] = True
    if spec.get("life") is not None:
        out["life"] = _seconds(spec.get("life"), K.LIFE)
    if isinstance(spec.get("window"), int) and not isinstance(spec.get("window"), bool):
        out["window"] = spec["window"]
    return out


# ---- one check per command: the clean fields, or None to ignore the command ---------------------------------
def _plain(_obj):
    return {}


def _position(obj):
    vals = _nums(obj, "x", "y")
    return None if vals is None else {"x": vals[0], "y": vals[1]}


def _point(obj):
    out = _position(obj)
    if out is None:
        return None
    out["label"] = _label(obj.get("label"))
    if obj.get("hold") is not None:
        out["hold"] = _seconds(obj.get("hold"), 0.0)
    return out


def _highlight(obj):
    r = _rect4(obj)
    return None if r is None else {**r, **_label_and_time(obj)}


def _circle(obj):
    vals = _nums(obj, "x", "y", "r")
    if vals is None or vals[2] <= 0:
        return None
    return {**dict(zip(("x", "y", "r"), vals)), **_label_and_time(obj)}


def _arrow(obj):
    vals = _nums(obj, "x0", "y0", "x1", "y1")
    if vals is None:
        return None
    x0, y0, x1, y1 = vals
    if math.hypot(x1 - x0, y1 - y0) < 4:
        return None
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, **_label_and_time(obj)}


def _label_and_time(obj):
    return {"label": _label(obj.get("label")), "seconds": _seconds(obj.get("seconds"))}


def _draw(obj):
    spec = clean_spec(obj.get("spec"))
    return {"spec": spec} if spec else None


def _move(obj):
    el = _rect4(obj.get("el"))
    return {"id": str(obj.get("id") or ""), "el": el} if el and obj.get("id") else None


def _shift(obj):
    vals = _nums(obj, "dx", "dy")
    return None if vals is None else {"id": str(obj.get("id") or ""), "dx": vals[0], "dy": vals[1]}


def _dismiss(obj):
    return {"id": str(obj.get("id") or ""), "by": "client" if obj.get("by") == "client" else "user"}


def _erase(obj):
    if isinstance(obj.get("name"), str) and _NAME.fullmatch(obj["name"]):
        return {"name": obj["name"]}
    r = obj.get("rect")
    if isinstance(r, list) and len(r) == 4:
        vals = [_num(v) for v in r]
        if None not in vals and vals[2] > 0 and vals[3] > 0:
            return {"rect": vals}
    return None


def _clear_drawings(obj):
    return {"by": "user" if obj.get("by") == "user" else "model"}


def _settings(obj):
    out = {key: obj[key] for key in ("drawing", "visible", "follow", "bubbles") if isinstance(obj.get(key), bool)}
    if obj.get("speed") in K.SPEEDS:
        out["speed"] = obj["speed"]
    v = _num(obj.get("confirm_seconds"))
    if v is not None:
        out["confirm_seconds"] = max(1.0, min(K.MAX_CONFIRM, v))
    return out


def _status(obj):
    return {"state": str(obj.get("state") or "")[:20], "text": KC.fit(obj["text"], 28) if obj.get("text") else None}


def _confirm(obj):
    if not obj.get("id") or not obj.get("summary"):
        return None
    return {"id": str(obj["id"])[:64], "summary": KC.fit(obj["summary"], 60), "seconds": _num(obj.get("seconds"))}


def _bubble(obj):
    text = " ".join(str(obj.get("text") or "").split())[:400]
    if not text or obj.get("style") not in ("transcript", "say"):
        return None
    return {"style": obj["style"], "text": text}


def _notice(obj):
    text = KC.fit(obj.get("text") or "")
    return {"text": text} if text else None


_CHECKS = {
    "hide": _plain, "clear": _plain, "quit": _plain, "confirm_done": _plain, "cancel_preview": _plain,
    "point": _point, "click": _position, "typing": _position, "preview": _position,
    "highlight": _highlight, "circle": _circle, "arrow": _arrow,
    "draw": _draw, "move": _move, "shift": _shift, "dismiss": _dismiss, "erase": _erase,
    "clear_drawings": _clear_drawings, "settings": _settings,
    "status": _status, "confirm": _confirm, "bubble": _bubble, "notice": _notice,
}


def clean_message(obj):
    """Validate one command. Returns a clean dict, or None to ignore it."""
    cmd = obj.get("cmd") if isinstance(obj, dict) else None
    if not isinstance(cmd, str) or cmd not in _CHECKS:
        return None
    fields = _CHECKS[cmd](obj)
    return None if fields is None else {"cmd": cmd, **fields}
