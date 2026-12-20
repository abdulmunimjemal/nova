"""Pointer lane: a grounding model does the mouse work for one short instruction.

Ported from Freefall src/freefall/point/ (__init__.py, dexter.py, gestures.py, wire.py) and the
grounding fallback in live/resolve.py (ProviderGrounder).

The model writes `point "Click the Apply button"` (the `point` tool, or a line from an MCP client).
The configured grounder turns it into ordinary command lines (move, click, double, drag, scroll)
and every line goes through Nova's safety gate before anything happens, like any other action.

Grounders (setting pointer.grounder):
    off      the default: no pointer lane
    dexter   a dexter-server (protocol 106) at pointer.url, streaming frames at its control rate
    model    one vision model through Nova's provider layer (pointer.model "vendor:model"): it is
             asked for one `click X Y` line on a fresh screenshot

Freefall's numbers are kept: 20 s per instruction, 2 presses and 10 scrolls at most, JPEG quality 50,
warm-up 240 s, step and open timeouts 10 s, lit threshold 24, ws:// only to this Mac unless allowed.

Privacy: frames go to the grounder only while an instruction runs. ws:// to another host is refused
(frames would cross the network unencrypted) unless pointer.allow_cleartext is on. An optional guard
box (pointer.guard_box "x0,y0,x1,y1") refuses any frame lit outside it before it leaves Nova.
Never write a dexter key into the URL: it comes from providers.keys.api_key("dexter")
(NOVA_DEXTER_KEY or FREEFALL_DEXTER_KEY, or the Keychain).
"""
from __future__ import annotations

import base64
import math
import queue
import re
import shlex
import struct
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlsplit
from novakit.brain import providers
from novakit.brain.providers import keys as provider_keys
from novakit.brain.providers.http import is_loopback

# ------------------------------------------------------------------ constants (Freefall dexter.py, gestures.py)
JPEG_QUALITY = 50          # what Dexter's own client sends
LIT = 24                   # gray level above which a pixel counts as content
MAX_LIT_OUTSIDE = 0.02     # privacy.check limit
WARMUP_TIMEOUT_S = 240.0   # first MLX forward pass compiles kernels
STEP_TIMEOUT_S = 10.0
OPEN_TIMEOUT_S = 10.0
MAX_SECONDS = 20.0         # config.pointer_max_seconds
MAX_PRESSES = 2            # config.pointer_max_presses
MAX_SCROLLS = 10
CURSOR = [(0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (12, 12)]
PRESSES = ("click", "double", "drag", "scroll")
MOVE_MIN_PX = 3            # smaller moves are not worth a command
DRAG_MIN_PX = 4            # a hold released closer than this is a click
SCROLL_PX = 40             # one wheel line in Freefall's scroll grammar
GRID = 1000                # 0-1000 grid for Gemini-style models (commands.py)
PIXELS, NORM1000 = "pixels", "norm1000"
GROUNDERS = ("off", "dexter", "model")

# ------------------------------------------------------------------ wire (Freefall wire.py, protocol 106)
PROTOCOL_VERSION = 106
STATE_WIDTH = ROW_WIDTH = 5   # x, y (0..1 of the capture), left, right, scroll
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
STEP_STATUSES = {"none", "complete", "impossible"}
MAX_ROWS = 64


class PointerError(ValueError):
    """Bad pointer config or a grounder this client cannot use. Never carries a URL with a secret."""


class WireError(ValueError):
    """The server sent something this client does not accept."""


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def to_map(self) -> dict:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}


@dataclass(frozen=True)
class ServerConfig:
    control_hz: int
    request_stride: int
    images_per_request: int
    image_stride: int
    image_on_every_capture: bool
    button_threshold: float
    cursor_deadzone: float
    scroll_threshold: float
    scroll_gain: float
    combine: str
    model: str | None


@dataclass(frozen=True)
class Actions:
    session_id: str
    rows: tuple
    first_frame_id: int
    read_frame_id: int
    inference_ms: float
    step_status: str | None


# ---- msgpack: the library when present, else a small strict codec for the types the wire uses
try:  # pragma: no cover - depends on the environment
    import msgpack as _msgpack
except ImportError:  # .venv has no msgpack; the subset below is all protocol 106 needs
    _msgpack = None


def _mp_pack(obj: Any, out: bytearray) -> None:
    if obj is None:
        out.append(0xC0)
    elif obj is True:
        out.append(0xC3)
    elif obj is False:
        out.append(0xC2)
    elif isinstance(obj, int):
        if 0 <= obj < 0x80:
            out.append(obj)
        elif -32 <= obj < 0:
            out.append(obj & 0xFF)
        elif 0 <= obj <= 0xFFFFFFFFFFFFFFFF:
            for lim, code, fmt in ((0xFF, 0xCC, ">B"), (0xFFFF, 0xCD, ">H"), (0xFFFFFFFF, 0xCE, ">I"),
                                   (0xFFFFFFFFFFFFFFFF, 0xCF, ">Q")):
                if obj <= lim:
                    out.append(code)
                    out += struct.pack(fmt, obj)
                    break
        elif obj >= -(2 ** 63):
            for lim, code, fmt in ((-(2 ** 7), 0xD0, ">b"), (-(2 ** 15), 0xD1, ">h"), (-(2 ** 31), 0xD2, ">i"),
                                   (-(2 ** 63), 0xD3, ">q")):
                if obj >= lim:
                    out.append(code)
                    out += struct.pack(fmt, obj)
                    break
        else:
            raise ValueError("int out of msgpack range")
    elif isinstance(obj, float):
        out.append(0xCB)
        out += struct.pack(">d", obj)
    elif isinstance(obj, str):
        b = obj.encode("utf-8")
        n = len(b)
        if n < 32:
            out.append(0xA0 | n)
        elif n <= 0xFF:
            out += bytes([0xD9, n])
        elif n <= 0xFFFF:
            out.append(0xDA)
            out += struct.pack(">H", n)
        else:
            out.append(0xDB)
            out += struct.pack(">I", n)
        out += b
    elif isinstance(obj, (bytes, bytearray)):
        n = len(obj)
        if n <= 0xFF:
            out += bytes([0xC4, n])
        elif n <= 0xFFFF:
            out.append(0xC5)
            out += struct.pack(">H", n)
        else:
            out.append(0xC6)
            out += struct.pack(">I", n)
        out += bytes(obj)
    elif isinstance(obj, (list, tuple)):
        n = len(obj)
        if n < 16:
            out.append(0x90 | n)
        elif n <= 0xFFFF:
            out.append(0xDC)
            out += struct.pack(">H", n)
        else:
            out.append(0xDD)
            out += struct.pack(">I", n)
        for v in obj:
            _mp_pack(v, out)
    elif isinstance(obj, dict):
        n = len(obj)
        if n < 16:
            out.append(0x80 | n)
        elif n <= 0xFFFF:
            out.append(0xDE)
            out += struct.pack(">H", n)
        else:
            out.append(0xDF)
            out += struct.pack(">I", n)
        for k, v in obj.items():
            _mp_pack(k, out)
            _mp_pack(v, out)
    else:
        raise TypeError(f"cannot pack {type(obj).__name__}")


class _Reader:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.i + n > len(self.d):
            raise WireError("truncated msgpack")
        b = self.d[self.i:self.i + n]
        self.i += n
        return b

    def u(self, fmt: str) -> int:
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]


def _mp_unpack(r: _Reader, depth: int = 0) -> Any:
    if depth > 32:
        raise WireError("msgpack nested too deep")
    c = r.take(1)[0]
    if c < 0x80:
        return c
    if c >= 0xE0:
        return c - 0x100
    if 0x80 <= c <= 0x8F:
        return _mp_map(r, c & 0x0F, depth)
    if 0x90 <= c <= 0x9F:
        return [_mp_unpack(r, depth + 1) for _ in range(c & 0x0F)]
    if 0xA0 <= c <= 0xBF:
        return _mp_str(r.take(c & 0x1F))
    simple = {0xC0: None, 0xC2: False, 0xC3: True}
    if c in simple:
        return simple[c]
    ints = {0xCC: ">B", 0xCD: ">H", 0xCE: ">I", 0xCF: ">Q", 0xD0: ">b", 0xD1: ">h", 0xD2: ">i", 0xD3: ">q"}
    if c in ints:
        return r.u(ints[c])
    if c == 0xCA:
        return struct.unpack(">f", r.take(4))[0]
    if c == 0xCB:
        return struct.unpack(">d", r.take(8))[0]
    lens = {0xD9: ">B", 0xDA: ">H", 0xDB: ">I"}
    if c in lens:
        return _mp_str(r.take(r.u(lens[c])))
    bins = {0xC4: ">B", 0xC5: ">H", 0xC6: ">I"}
    if c in bins:
        return r.take(r.u(bins[c]))
    if c in (0xDC, 0xDD):
        n = r.u(">H" if c == 0xDC else ">I")
        if n > len(r.d):
            raise WireError("bad msgpack array length")
        return [_mp_unpack(r, depth + 1) for _ in range(n)]
    if c in (0xDE, 0xDF):
        return _mp_map(r, r.u(">H" if c == 0xDE else ">I"), depth)
    raise WireError("unsupported msgpack type")


def _mp_str(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        raise WireError("bad utf-8 in msgpack") from None


def _mp_map(r: _Reader, n: int, depth: int) -> dict:
    if n > len(r.d):
        raise WireError("bad msgpack map length")
    out = {}
    for _ in range(n):
        k = _mp_unpack(r, depth + 1)
        if not isinstance(k, str):     # strict_map_key
            raise WireError("msgpack map key is not a string")
        out[k] = _mp_unpack(r, depth + 1)
    return out


def packb(obj: Any) -> bytes:
    if _msgpack is not None:
        return _msgpack.packb(obj, use_bin_type=True)
    out = bytearray()
    _mp_pack(obj, out)
    return bytes(out)


def unpackb(data: bytes) -> Any:
    if _msgpack is not None:
        return _msgpack.unpackb(data, raw=False, strict_map_key=True)
    r = _Reader(data)
    v = _mp_unpack(r)
    if r.i != len(data):
        raise WireError("trailing bytes after msgpack")
    return v


# ---- encode
def pack(kind: str, **fields: Any) -> bytes:
    return packb({"type": kind, **fields})


def wire_config(package_version: str) -> bytes:
    return pack("config", protocol_version=PROTOCOL_VERSION, package_version=package_version, platform="macos",
                features=[])


def wire_view(display: Rect, wanted: Rect) -> bytes:
    return pack("view", display=display.to_map(), wanted=wanted.to_map())


def wire_warmup(jpeg: bytes) -> bytes:
    return pack("warmup", frame=jpeg)


def wire_session(kind: str, session_id: str) -> bytes:
    if kind not in ("session_begin", "session_end") or not SESSION_ID.match(session_id):
        raise ValueError("bad session message")
    return pack(kind, session_id=session_id)


def wire_instruction(session_id: str, text: str, frame_id: int) -> bytes:
    if not text.strip():
        raise ValueError("blank instruction")
    return pack("instruction", session_id=session_id, text=text, frame_id=frame_id)


def wire_obs(session_id: str, jpeg: bytes, state, frame_id: int, t: float, request: bool) -> bytes:
    if len(state) != STATE_WIDTH:
        raise ValueError("state needs 5 values")
    return pack("obs", session_id=session_id, frame=jpeg, state=[float(v) for v in state], frame_id=frame_id,
                t=float(t), request=bool(request))


def wire_keepalive() -> bytes:
    return pack("keepalive")


# ---- decode (strict: anything malformed raises WireError)
def _field(raw: Any, name: str, kind) -> Any:
    if not isinstance(raw, dict) or name not in raw:
        raise WireError(f"missing field {name!r}")
    value = raw[name]
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise WireError(f"field {name!r} has the wrong type")
    return value


def _int(raw: Any, name: str, low: int = -(2 ** 53), high: int = 2 ** 53) -> int:
    value = _field(raw, name, int)
    if not low <= value <= high:
        raise WireError(f"field {name!r} out of range")
    return value


def _num(raw: Any, name: str) -> float:
    value = _field(raw, name, (int, float))
    if isinstance(value, bool) or not math.isfinite(value):
        raise WireError(f"field {name!r} must be a finite number")
    return float(value)


def _rect(raw: Any) -> Rect:
    r = Rect(*(_int(raw, k, -(2 ** 20), 2 ** 20) for k in ("x", "y", "w", "h")))
    if r.w < 1 or r.h < 1:
        raise WireError("rect needs a positive size")
    return r


def _session_id(raw: Any) -> str:
    sid = _field(raw, "session_id", str)
    if not SESSION_ID.match(sid):
        raise WireError("bad session id")
    return sid


def decode(data: Any) -> tuple[str, Any]:
    """(type, value) for one server message. Raises WireError."""
    if not isinstance(data, (bytes, bytearray)):
        raise WireError("expected a binary message")
    try:
        raw = unpackb(bytes(data))
    except WireError:
        raise
    except Exception as exc:
        raise WireError("not msgpack") from exc
    kind = _field(raw, "type", str)
    if kind == "server_config":
        if raw.get("protocol_version") != PROTOCOL_VERSION or isinstance(raw.get("protocol_version"), bool):
            raise WireError(f"server speaks protocol {raw.get('protocol_version')!r}, this client {PROTOCOL_VERSION}")
        sched, play, combine = (_field(raw, k, dict) for k in ("image_schedule", "play", "combine"))
        model = raw.get("model")
        return kind, ServerConfig(
            control_hz=_int(raw, "control_hz", 1, 240),
            request_stride=_int(sched, "request_stride", 1, 1000),
            images_per_request=_int(sched, "images_per_request", 1, 1000),
            image_stride=_int(sched, "image_stride", 1, 1000),
            image_on_every_capture=_field(sched, "image_on_every_capture", bool),
            button_threshold=_num(play, "button_threshold"),
            cursor_deadzone=_num(play, "cursor_deadzone"),
            scroll_threshold=_num(play, "scroll_threshold"),
            scroll_gain=_num(play, "scroll_gain"),
            combine=_field(combine, "name", str),
            model=model if isinstance(model, str) else None,
        )
    if kind == "view_set":
        return kind, _rect(_field(raw, "capture", dict))
    if kind == "view_refused":
        return kind, _field(raw, "reason", str)[:300]
    if kind in ("warmup_done", "keepalive"):
        return kind, None
    if kind in ("session_ready", "session_ended"):
        return kind, _session_id(raw)
    if kind == "obs_ack":
        return kind, (_session_id(raw), _int(raw, "frame_id"))
    if kind == "actions":
        rows = _field(raw, "rows", list)
        if not 1 <= len(rows) <= MAX_ROWS:
            raise WireError("actions need 1 to 64 rows")
        parsed = []
        for row in rows:
            if not isinstance(row, list) or len(row) != ROW_WIDTH:
                raise WireError("an action row needs 5 values")
            parsed.append(tuple(_num({"v": v}, "v") for v in row))
        status = raw.get("step_status")
        if status is not None and (not isinstance(status, str) or status not in STEP_STATUSES):
            raise WireError(f"unknown step_status {status!r}")
        out = Actions(session_id=_session_id(raw), rows=tuple(parsed), first_frame_id=_int(raw, "first_frame_id"),
                      read_frame_id=_int(raw, "read_frame_id"), inference_ms=_num(raw, "inference_ms"),
                      step_status=status)
        if out.first_frame_id <= out.read_frame_id:
            raise WireError("first_frame_id must be after read_frame_id")
        return kind, out
    raise WireError(f"unexpected message {kind!r}")


# ------------------------------------------------------------------ gestures (Freefall gestures.py)
@dataclass(frozen=True)
class Gesture:
    kind: str   # move | hold | release | click | double | right | scroll
    x: float    # 0..1 of the capture
    y: float
    ticks: int = 0   # scroll: + up, - down (wheel lines)


def classify(rows, held: bool, button_threshold: float = 0.5, scroll_threshold: float = 0.5,
             scroll_gain: float = 1.0) -> Gesture:
    """The gesture one step's rows perform, given whether left was held before."""
    x, y = rows[-1][0], rows[-1][1]
    left = [r[2] > button_threshold for r in rows]
    if any(r[3] > button_threshold for r in rows):
        return Gesture("right", x, y)
    scroll = sum(r[4] for r in rows if abs(r[4]) >= scroll_threshold) * scroll_gain
    if scroll:
        ticks = int(scroll) or (1 if scroll > 0 else -1)
        return Gesture("scroll", x, y, ticks)
    presses = sum(1 for before, now in zip([held, *left[:-1]], left) if now and not before)
    if presses >= 2:
        return Gesture("double", x, y)
    if all(left):
        return Gesture("hold", x, y)
    if held:
        return Gesture("release", x, y)
    if left[0] or presses:
        return Gesture("click", x, y)
    return Gesture("move", x, y)


def to_px(x: float, y: float, capture: Rect) -> tuple[int, int]:
    """0..1 of the capture to frame pixels (same rule as Dexter's own client)."""
    px = round(capture.x + min(max(x, 0.0), 1.0) * capture.w)
    py = round(capture.y + min(max(y, 0.0), 1.0) * capture.h)
    return min(px, capture.x + capture.w - 1), min(py, capture.y + capture.h - 1)


@dataclass
class Lane:
    """Gesture to command lines, with the hold and last-commanded-point state. A hold is never sent as a
    raw button press: it becomes one `drag` when Dexter lets go (or a `click` when it did not move), so a
    run that stops mid-hold leaves no button down."""
    capture: Rect
    cursor: tuple[int, int] | None = None
    hold_from: tuple[int, int] | None = None
    sent: list[str] = field(default_factory=list)

    @property
    def held(self) -> bool:
        return self.hold_from is not None

    def lines(self, g: Gesture) -> list[str]:
        x, y = to_px(g.x, g.y, self.capture)
        out: list[str] = []
        if g.kind == "hold":
            if self.hold_from is None:
                self.hold_from = (x, y)
        elif g.kind == "release":
            sx, sy = self.hold_from or (x, y)
            self.hold_from = None
            if abs(sx - x) + abs(sy - y) < DRAG_MIN_PX:
                out.append(f"click {sx} {sy}")
            else:
                out.append(f"drag {sx} {sy} {x} {y}")
        elif self.held:
            self.hold_from = None     # Dexter changed its mind: nothing was pressed
        if g.kind == "click":
            out.append(f"click {x} {y}")
        elif g.kind == "double":
            out.append(f"double {x} {y}")
        elif g.kind == "right":
            out.append(f"click {x} {y} right")
        elif g.kind == "scroll":
            out.append(f"scroll {x} {y} 0 {-g.ticks * SCROLL_PX}")
        elif g.kind == "move":
            last = self.cursor
            if last is None or abs(last[0] - x) + abs(last[1] - y) >= MOVE_MIN_PX:
                out.append(f"move {x} {y}")
                self.cursor = (x, y)
        else:
            self.cursor = (x, y)
        self.sent.extend(out)
        return out


def presses_twice(rows, threshold: float = 0.5) -> bool:
    """A double click: wait for the whole step before asking again."""
    for column in (2, 3):
        down = [r[column] >= threshold for r in rows]
        if sum(1 for before, now in zip([False, *down[:-1]], down) if now and not before) >= 2:
            return True
    return False


# ------------------------------------------------------------------ command lines -> Nova computer actions
LINE_VERBS = {"move": "move", "hover": "move", "mouse_move": "move", "click": "click", "double": "double",
              "doubleclick": "double", "dblclick": "double", "rightclick": "right", "drag": "drag",
              "scroll": "scroll", "type": "type", "write": "type", "press": "press", "hotkey": "press",
              "keypress": "press", "key": "press", "wait": "wait", "sleep": "wait", "point": "point",
              "done": "done", "finish": "done", "say": "say"}


def parse_line(line: str) -> tuple[str, dict]:
    """One Freefall command line -> (verb, args). Raises ValueError for anything it cannot read.
    Lenient like Freefall: smart quotes, bullets and `click(10, 20)` are accepted."""
    s = str(line or "").strip().strip("`")
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    s = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", s)
    s = re.sub(r"^(\w+)\(([^)]*)\)\s*$", lambda m: m.group(1) + " " + m.group(2).replace(",", " "), s)
    if not s:
        raise ValueError("empty line")
    try:
        parts = shlex.split(s)
    except ValueError:
        parts = s.split()
    verb = LINE_VERBS.get(parts[0].lower())
    if verb is None:
        raise ValueError(f"unknown command {parts[0]!r}")
    rest = parts[1:]

    def nums(n):
        if len(rest) < n:
            raise ValueError(f"{parts[0]} needs {n} numbers")
        try:
            return [int(round(float(v))) for v in rest[:n]]
        except ValueError:
            raise ValueError(f"{parts[0]} needs numbers") from None

    if verb == "move":
        x, y = nums(2)
        return "move", {"x": x, "y": y}
    if verb in ("click", "double", "right"):
        x, y = nums(2)
        button, clicks = "left", 1
        for t in (w.lower() for w in rest[2:]):
            if t in ("left", "right", "middle"):
                button = t
            elif re.fullmatch(r"x[1-3]", t):
                clicks = int(t[1])
        if verb == "double":
            clicks = 2
        if verb == "right":
            button = "right"
        return "click", {"x": x, "y": y, "button": button, "clicks": clicks}
    if verb == "drag":
        x1, y1, x2, y2 = nums(4)
        return "drag", {"x1": x1, "y1": y1, "x2": x2, "y2": y2}
    if verb == "scroll":
        x, y, dx, dy = nums(4)
        return "scroll", {"x": x, "y": y, "dx": dx, "dy": dy}
    if verb == "type":
        text = " ".join(rest)
        if not text:
            raise ValueError("type needs text")
        if len(text) > 2000:
            raise ValueError("type text is longer than 2000 characters")
        return "type", {"text": text}
    if verb == "press":
        if not rest:
            raise ValueError("press needs a key")
        return "press", {"keys": rest[0]}
    if verb == "wait":
        ms = nums(1)[0] if rest else 500
        return "wait", {"ms": max(0, min(ms, 10_000))}
    if verb == "point":
        text = " ".join(rest).strip()
        if not text:
            raise ValueError("point needs an instruction")
        return "point", {"instruction": text}
    return verb, {"text": " ".join(rest)}


def line_to_action(line: str) -> tuple[str, dict] | None:
    """A gesture or typing line -> (computer.run action name, input), or None for done/say/point/wait.
    Coordinates are pixels of Nova's screenshot (computer.screenshot), the space computer.run uses."""
    verb, a = parse_line(line)
    if verb == "move":
        return "mouse_move", {"coordinate": [a["x"], a["y"]]}
    if verb == "click":
        name = {"right": "right_click", "middle": "middle_click"}.get(a["button"])
        if name is None:
            name = {1: "left_click", 2: "double_click", 3: "triple_click"}[a["clicks"]]
        return name, {"coordinate": [a["x"], a["y"]]}
    if verb == "drag":
        return "left_click_drag", {"start_coordinate": [a["x1"], a["y1"]], "coordinate": [a["x2"], a["y2"]]}
    if verb == "scroll":
        dx, dy = a["dx"], a["dy"]
        if abs(dy) >= abs(dx):
            direction, amount = ("down" if dy > 0 else "up"), abs(dy)
        else:
            direction, amount = ("right" if dx > 0 else "left"), abs(dx)
        return "scroll", {"coordinate": [a["x"], a["y"]], "scroll_direction": direction,
                          "scroll_amount": max(1, round(amount / SCROLL_PX))}
    if verb == "type":
        return "type", {"text": a["text"]}
    if verb == "press":
        return "key", {"text": a["keys"]}
    if verb == "wait":
        return "wait", {"duration": a["ms"] / 1000}
    return None


# ------------------------------------------------------------------ URLs and the privacy guard
def check_url(url: str) -> str:
    """Validate a dexter-server URL. Errors never echo the URL: it may hold a secret."""
    try:
        parts = urlsplit(url)
        has_userinfo = parts.username is not None or parts.password is not None or "@" in parts.netloc
    except ValueError:
        raise PointerError("dexter url is not a valid URL") from None
    if has_userinfo or "@" in url.split("/ws", 1)[0]:
        raise PointerError("dexter url must not carry a user or password; set NOVA_DEXTER_KEY instead")
    if parts.scheme not in ("ws", "wss") or not parts.hostname:
        raise PointerError(f"dexter url must be ws:// or wss://host:port/ws (got scheme {parts.scheme or 'none'!r})")
    if parts.path != "/ws" or parts.query or parts.fragment:
        raise PointerError("dexter-server speaks on the /ws path only")
    return url


def cleartext_remote(url: str) -> bool:
    """ws:// to a host other than this Mac: frames would cross the network unencrypted."""
    parts = urlsplit(url)
    return parts.scheme == "ws" and not is_loopback(parts.hostname)


def pointer_url(url: str, allow_cleartext: bool = False) -> str:
    if not url:
        raise PointerError("the dexter pointer needs pointer.url (for example ws://127.0.0.1:8770/ws)")
    check_url(url)
    if cleartext_remote(url) and not allow_cleartext:
        raise PointerError("that dexter url would send screen frames to another host unencrypted. Use wss:// or an "
                           "SSH tunnel to a 127.0.0.1 port, or turn on pointer.allow_cleartext on a network you trust")
    return url


def parse_box(text: str) -> tuple[int, int, int, int] | None:
    if not text:
        return None
    try:
        x0, y0, x1, y1 = (int(v) for v in str(text).split(","))
    except ValueError:
        raise PointerError("pointer.guard_box must be x0,y0,x1,y1") from None
    if x1 <= x0 or y1 <= y0:
        raise PointerError("pointer.guard_box must be x0,y0,x1,y1 with x1 > x0 and y1 > y0")
    return x0, y0, x1, y1


# ------------------------------------------------------------------ images (Quartz, no Pillow in the venv)
class QuartzImages:
    """JPEG decode, gray levels, crop, cursor drawing and JPEG encode with CoreGraphics."""

    @staticmethod
    def decode(jpeg: bytes):
        import Quartz
        from Foundation import NSData
        src = Quartz.CGImageSourceCreateWithData(NSData.dataWithBytes_length_(jpeg, len(jpeg)), None)
        img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None) if src is not None else None
        if img is None:
            raise ValueError("not a JPEG frame")
        return img

    @staticmethod
    def size(img) -> tuple[int, int]:
        import Quartz
        return int(Quartz.CGImageGetWidth(img)), int(Quartz.CGImageGetHeight(img))

    def gray(self, img):
        import numpy as np
        import Quartz
        w, h = self.size(img)
        buf = bytearray(w * h)
        ctx = Quartz.CGBitmapContextCreate(buf, w, h, 8, w, Quartz.CGColorSpaceCreateDeviceGray(),
                                           Quartz.kCGImageAlphaNone)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), img)
        return np.frombuffer(bytes(buf), dtype=np.uint8).reshape(h, w)

    def lit_bbox(self, img) -> tuple[int, int, int, int] | None:
        """(x0, y0, x1, y1) exclusive, like PIL getbbox, of pixels brighter than LIT."""
        import numpy as np
        g = self.gray(img) > LIT
        ys, xs = np.nonzero(g)
        if not len(xs):
            return None
        return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1

    def lit_outside(self, img, box) -> float:
        """Share of lit pixels outside box (x0, y0, x1, y1, inclusive), Freefall privacy.lit_outside."""
        g = self.gray(img) > LIT
        h, w = g.shape
        x0, y0, x1, y1 = box
        inside = g[max(y0, 0):min(y1, h - 1) + 1, max(x0, 0):min(x1, w - 1) + 1]
        n_inside = inside.size
        return float(g.sum() - inside.sum()) / max(1, w * h - n_inside)

    def encode(self, img, capture: Rect, cursor: tuple[int, int] | None, quality: float = JPEG_QUALITY / 100) -> bytes:
        import Quartz
        from Foundation import NSMutableData
        crop = Quartz.CGImageCreateWithImageInRect(img, Quartz.CGRectMake(capture.x, capture.y, capture.w, capture.h))
        w, h = capture.w, capture.h
        ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                           Quartz.kCGImageAlphaNoneSkipLast)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), crop)
        if cursor is not None:
            cx, cy = cursor[0] - capture.x, cursor[1] - capture.y
            Quartz.CGContextBeginPath(ctx)
            for i, (dx, dy) in enumerate(CURSOR):
                px, py = cx + dx, h - (cy + dy)   # CoreGraphics y runs up
                (Quartz.CGContextMoveToPoint if i == 0 else Quartz.CGContextAddLineToPoint)(ctx, px, py)
            Quartz.CGContextClosePath(ctx)
            Quartz.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
            Quartz.CGContextSetRGBStrokeColor(ctx, 0, 0, 0, 1)
            Quartz.CGContextDrawPath(ctx, Quartz.kCGPathFillStroke)
        out = Quartz.CGBitmapContextCreateImage(ctx)
        data = NSMutableData.data()
        dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
        Quartz.CGImageDestinationAddImage(dest, out, {Quartz.kCGImageDestinationLossyCompressionQuality: quality})
        Quartz.CGImageDestinationFinalize(dest)
        return bytes(data)


def make_guard(box, images) -> Callable[[bytes], None] | None:
    """privacy.check against a guard box: raises when more than 2% of the frame outside is lit."""
    if box is None:
        return None

    def guard(jpeg: bytes) -> None:
        frac = images.lit_outside(images.decode(jpeg), box)
        if frac > MAX_LIT_OUTSIDE:
            raise RuntimeError(f"frame shows content outside the allowed box ({frac:.1%} lit); refusing to continue")
    return guard


# ------------------------------------------------------------------ frames
@dataclass
class Frame:
    jpeg: bytes
    seq: int
    width: int
    height: int


class ScreenFrames:
    """Frames on demand from a capture function (Nova's computer.screenshot: no input is posted).
    A new capture at most every `min_interval` seconds; the same frame is served in between."""

    def __init__(self, capture: Callable[[], bytes], images=None, min_interval: float = 0.1, clock=time.monotonic):
        self.capture, self.images, self.min_interval, self.clock = capture, images or QuartzImages(), min_interval, clock
        self._last: Frame | None = None
        self._at = -1e9

    def newest(self) -> Frame | None:
        now = self.clock()
        if self._last is None or now - self._at >= self.min_interval:
            try:
                jpeg = self.capture()
            except Exception:
                jpeg = None
            if jpeg:
                w, h = self.images.size(self.images.decode(jpeg))
                self._last = Frame(jpeg, (self._last.seq + 1) if self._last else 1, w, h)
                self._at = now
        return self._last


# ------------------------------------------------------------------ results
@dataclass
class PointResult:
    status: str   # done | pressed (dry-run) | impossible | timeout | stopped | error | not found
    detail: str = ""
    steps: int = 0
    step_ms: list = field(default_factory=list)
    inference_ms: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    setup_ms: float = 0.0
    first_press_ms: float | None = None
    capture: Rect | None = None

    def summary(self) -> str:
        s = f"pointer {self.status}"
        if self.detail:
            s += f" ({self.detail})"
        if self.step_ms:
            o = sorted(self.step_ms)
            s += f", {self.steps} steps, step median {o[len(o) // 2]:.0f} ms, max {o[-1]:.0f} ms"
        if self.inference_ms:
            o = sorted(self.inference_ms)
            s += f", inference median {o[len(o) // 2]:.0f} ms"
        s += f", setup {self.setup_ms:.0f} ms"
        if self.first_press_ms is not None:
            s += f", first press {self.first_press_ms:.0f} ms"
        return s


# ------------------------------------------------------------------ Dexter (threads instead of asyncio)
@dataclass
class _Steps:
    """Request pacing, ported from Dexter's step player."""
    stride: int
    last_request: int | None = None
    awaiting: bool = False
    request_after: int = 0
    steps_end: int = 0
    rows: deque = field(default_factory=deque)

    def due(self, frame: int) -> bool:
        if self.last_request is None:
            return True
        return not self.awaiting and frame >= self.request_after and frame - self.last_request >= self.stride

    def requested(self, frame: int) -> None:
        self.last_request = frame
        self.awaiting = True

    def take(self, actions: Actions, frame: int) -> None:
        start = max(frame, self.steps_end)
        end = start + len(actions.rows)
        self.steps_end = end
        self.awaiting = False
        offset = actions.first_frame_id - actions.read_frame_id
        self.request_after = end if presses_twice(actions.rows) else start + max(1, len(actions.rows) - offset)
        self.rows.extend((start + i, row) for i, row in enumerate(actions.rows))


class _WS:
    """websocket-client connection with the timeouts Dexter needs. recv returns bytes."""

    def __init__(self, url: str, key: str | None):
        import websocket
        headers = [f"Authorization: Bearer {key}"] if key else []
        # Loopback dexter servers never go through a proxy (keys and frames stay on this Mac).
        self.ws = websocket.create_connection(url, header=headers, timeout=OPEN_TIMEOUT_S, enable_multithread=True,
                                              http_no_proxy=["localhost", "127.0.0.1", "::1"])

    def send(self, data: bytes) -> None:
        self.ws.send_binary(data)

    def recv(self, timeout: float | None = None):
        self.ws.settimeout(timeout)
        try:
            return self.ws.recv()
        except Exception as exc:
            if type(exc).__name__ in ("WebSocketTimeoutException", "TimeoutError", "timeout"):
                raise TimeoutError from None
            raise

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


class DexterPointer:
    name = "dexter"

    def __init__(self, url: str, *, key: str | None = None, max_seconds: float = MAX_SECONDS, guard=None,
                 draw_cursor: bool = True, package_version: str = "nova", connect: Callable | None = None,
                 max_presses: int = MAX_PRESSES, max_scrolls: int = MAX_SCROLLS, images=None):
        self.url = check_url(url)
        self.key = key
        self.max_seconds = max_seconds
        self.max_presses = max_presses
        self.max_scrolls = max_scrolls
        self.guard = guard
        self.draw_cursor = draw_cursor
        self.package_version = package_version
        self._connect = connect
        self.images = images or QuartzImages()
        self._stop_after_press = False

    def _source(self, frame):
        if self.guard is not None:
            self.guard(frame.jpeg)
        return self.images.decode(frame.jpeg)

    def _encode(self, img, capture: Rect, cursor) -> bytes:
        return self.images.encode(img, capture, cursor if self.draw_cursor else None)

    def _open(self):
        if self._connect is not None:
            return self._connect(self.url)
        return _WS(self.url, self.key)

    @staticmethod
    def _expect(ws, kinds: set, timeout: float):
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise PointerError(f"no {'/'.join(sorted(kinds))} from dexter-server in {timeout:.0f} s")
            try:
                raw = ws.recv(left)
            except TimeoutError:
                continue
            kind, value = decode(raw)
            if kind in kinds:
                return kind, value
            if kind not in ("obs_ack", "keepalive", "actions"):
                raise PointerError(f"unexpected {kind} from dexter-server")

    def probe(self, timeout: float = 3.0) -> str:
        """One config handshake, no frames."""
        t0 = time.perf_counter()
        try:
            ws = self._open()
        except Exception as exc:
            raise PointerError(f"cannot reach the dexter-server ({type(exc).__name__})") from exc
        try:
            ws.send(wire_config(self.package_version))
            _, cfg = self._expect(ws, {"server_config"}, timeout)
        finally:
            ws.close()
        return f"model {cfg.model or 'unnamed'}, {cfg.control_hz} Hz, handshake {(time.perf_counter() - t0) * 1000:.0f} ms"

    def point(self, instruction: str, *, frames, dispatch: Callable[[str], bool],
              should_stop: Callable[[], bool] = lambda: False, stop_after_press: bool = False, how: str = "click") -> PointResult:
        """Run one instruction to done, impossible, timeout or a stop (Dexter reads from the words how to press). stop_after_press: end with "pressed"
        after the first press line ran (dry-run: nothing changes on screen, so Dexter would never see done)."""
        self._stop_after_press = stop_after_press
        if not instruction.strip():
            return PointResult("error", "empty instruction")
        t_start = time.perf_counter()
        frame = frames.newest()
        if frame is None:
            return PointResult("error", "no frame")
        try:
            img = self._source(frame)
        except Exception as exc:
            return PointResult("error", f"frame guard: {exc}")
        try:
            ws = self._open()
        except Exception as exc:
            return PointResult("error", f"cannot reach the dexter-server: {type(exc).__name__}")
        try:
            return self._session(ws, instruction, frames, frame, img, dispatch, should_stop, t_start)
        except (PointerError, WireError) as exc:
            return PointResult("error", str(exc)[:300])
        except (OSError, TimeoutError) as exc:
            return PointResult("error", f"dexter-server connection: {type(exc).__name__}")
        except Exception as exc:
            return PointResult("error", f"dexter-server: {type(exc).__name__}: {str(exc)[:200]}")
        finally:
            ws.close()

    def _session(self, ws, instruction, frames, frame, img, dispatch, should_stop, t_start) -> PointResult:
        ws.send(wire_config(self.package_version))
        _, cfg = self._expect(ws, {"server_config"}, OPEN_TIMEOUT_S)
        if not cfg.image_on_every_capture or cfg.combine != "play_steps":
            raise PointerError("this dexter-server does not serve a step model")
        size = (frame.width, frame.height)
        display = Rect(0, 0, *size)
        box = self.images.lit_bbox(img)
        wanted = Rect(box[0], box[1], box[2] - box[0], box[3] - box[1]) if box else display
        ws.send(wire_view(display, wanted))
        kind, value = self._expect(ws, {"view_set", "view_refused"}, OPEN_TIMEOUT_S)
        if kind == "view_refused" and wanted != display:
            ws.send(wire_view(display, display))
            kind, value = self._expect(ws, {"view_set", "view_refused"}, OPEN_TIMEOUT_S)
        if kind == "view_refused":
            raise PointerError(f"dexter-server refused the {size[0]}x{size[1]} frame: {value}")
        capture: Rect = value
        if capture.x < 0 or capture.y < 0 or capture.x + capture.w > size[0] or capture.y + capture.h > size[1]:
            raise PointerError(f"dexter-server set a view {capture} outside the {size[0]}x{size[1]} frame")
        lane = Lane(capture, cursor=(capture.x + capture.w // 2, capture.y + capture.h // 2))
        ws.send(wire_warmup(self._encode(img, capture, lane.cursor)))
        self._expect(ws, {"warmup_done"}, WARMUP_TIMEOUT_S)
        sid = "nv_" + uuid.uuid4().hex[:20]
        ws.send(wire_session("session_begin", sid))
        self._expect(ws, {"session_ready"}, OPEN_TIMEOUT_S)
        result = PointResult("timeout", capture=capture)
        result.setup_ms = (time.perf_counter() - t_start) * 1000
        try:
            self._play(ws, sid, cfg, instruction, frames, frame, img, lane, dispatch, should_stop, result)
        finally:
            result.lines = list(lane.sent)
            try:
                ws.send(wire_session("session_end", sid))
                self._expect(ws, {"session_ended"}, 2.0)
            except Exception:
                pass
        return result

    def _play(self, ws, sid, cfg, instruction, frames, frame, img, lane, dispatch, should_stop, result):
        hz = cfg.control_hz
        steps = _Steps(cfg.request_stride)
        lines_q: queue.Queue = queue.Queue()
        failed: list[str] = []
        requested_at: dict[int, float] = {}
        state = [0.5, 0.5, 0.0, 0.0, 0.0]
        cx, cy = lane.cursor
        state[0], state[1] = (cx - lane.capture.x) / lane.capture.w, (cy - lane.capture.y) / lane.capture.h
        t0 = time.perf_counter()
        ending: list[str] = []
        used = {False: 0, True: 0}   # click-like presses, scrolls
        dropped: list[str] = []
        recv_error: list[BaseException] = []
        lock = threading.Lock()
        quit_flag = threading.Event()

        def drop(reason: str) -> None:
            dropped.append(reason)
            result.status, result.detail = "error", reason
            while not lines_q.empty():
                lines_q.get_nowait()

        def frame_now() -> int:
            return int((time.perf_counter() - t0) * hz)

        def sender() -> None:
            while True:
                line = lines_q.get()
                if line is None or dropped:
                    return
                try:
                    ok = dispatch(line)
                except Exception as exc:
                    ok = False
                    failed.append(f"{line}: {type(exc).__name__}")
                if not ok:
                    failed.append(line)
                    return
                if result.first_press_ms is None and line.split()[0] in PRESSES:
                    result.first_press_ms = (time.perf_counter() - t0) * 1000
                    if self._stop_after_press:
                        ending.append("pressed")
                        return

        def receiver() -> None:
            try:
                while not quit_flag.is_set():
                    try:
                        raw = ws.recv(0.2)
                    except TimeoutError:
                        continue
                    kind, value = decode(raw)
                    if kind != "actions":
                        if kind in ("obs_ack", "keepalive"):
                            continue
                        raise PointerError(f"unexpected {kind} during a session")
                    if value.session_id != sid:
                        raise PointerError("actions for another session")
                    with lock:
                        sent = requested_at.pop(value.read_frame_id, None)
                        if sent is not None:
                            result.step_ms.append((time.perf_counter() - sent) * 1000)
                        result.inference_ms.append(value.inference_ms)
                        result.steps += 1
                        steps.take(value, frame_now())
                    if value.step_status in ("complete", "impossible"):
                        ending.append("done" if value.step_status == "complete" else "impossible")
                        return
                    g = classify(value.rows, lane.held, cfg.button_threshold, cfg.scroll_threshold, cfg.scroll_gain)
                    for line in lane.lines(g):
                        verb = line.split()[0]
                        used[verb == "scroll"] += verb in PRESSES
                        if used[False] > self.max_presses or used[True] > self.max_scrolls:
                            # The screen did not show the effect Dexter wanted, so it presses again.
                            # Never repeat a click without limit.
                            result.detail = (f"press limit ({self.max_presses} clicks, {self.max_scrolls} scrolls) "
                                             "reached")
                            ending.append("stopped")
                            return
                        lines_q.put_nowait(line)
            except BaseException as exc:   # noqa: BLE001 - surfaced to the main loop
                recv_error.append(exc)

        ws.send(wire_instruction(sid, instruction, 0))
        send_t = threading.Thread(target=sender, daemon=True, name="pointer-send")
        recv_t = threading.Thread(target=receiver, daemon=True, name="pointer-recv")
        send_t.start()
        recv_t.start()
        seq = frame.seq
        cached: tuple = (None, b"")
        last_frame_id = -1
        try:
            while True:
                if ending:
                    result.status = ending[0]
                    break
                if not recv_t.is_alive():
                    if recv_error:
                        raise recv_error[0]
                    result.status = ending[0] if ending else "error"
                    break
                if failed or not send_t.is_alive():
                    result.status, result.detail = "stopped", f"command not run: {failed[0] if failed else '?'}"
                    if ending:
                        result.status, result.detail = ending[0], ""
                    break
                if should_stop():
                    result.status, result.detail = "stopped", "interrupted"
                    break
                if time.perf_counter() - t0 > self.max_seconds:
                    result.status, result.detail = "timeout", f"no done after {self.max_seconds:.0f} s"
                    break
                fid = frame_now()
                if fid <= last_frame_id:
                    time.sleep(max(0.0, (last_frame_id + 1) / hz - (time.perf_counter() - t0)))
                    continue
                last_frame_id = fid
                newest = frames.newest()
                if newest is not None and newest.seq != seq:
                    if (newest.width, newest.height) != (frame.width, frame.height):
                        drop("frame size changed")
                        break
                    try:
                        img = self._source(newest)   # guard every new frame
                    except Exception as exc:
                        drop(f"frame guard refused a frame mid-run: {str(exc)[:200]}")
                        break
                    seq = newest.seq
                with lock:
                    while steps.rows and steps.rows[0][0] <= fid:
                        _, row = steps.rows.popleft()
                        state = [row[0], row[1], float(row[2] > cfg.button_threshold),
                                 float(row[3] > cfg.button_threshold),
                                 row[4] if abs(row[4]) >= cfg.scroll_threshold else 0.0]
                    request = steps.due(fid)
                    if request:
                        steps.requested(fid)
                        requested_at[fid] = time.perf_counter()
                key = (seq, to_px(state[0], state[1], lane.capture))
                if key != cached[0]:
                    cached = (key, self._encode(img, lane.capture, key[1]))
                ws.send(wire_obs(sid, cached[1], tuple(state), fid, fid / hz, request))
                state[4] = 0.0   # a scroll is reported once
        finally:
            quit_flag.set()
            lines_q.put_nowait(None)
            recv_t.join(1.0)
            send_t.join(STEP_TIMEOUT_S)    # let lines already decided finish: they are short and gated
            if send_t.is_alive() and result.status == "done":
                result.status, result.detail = "timeout", "waiting for command acknowledgement"
            if failed and result.status not in ("stopped", "error"):
                result.status, result.detail = "stopped", f"command not run: {failed[0]}"


# ------------------------------------------------------------------ one vision model as the grounder
def model_space(spec: str) -> str:
    """Freefall commands.model_space: Gemini (and Qwen3-VL, DeepSeek Flash) point on a 0-1000 grid."""
    s = spec.lower()
    vendor, _, model = s.partition(":")
    name = model.rsplit("/", 1)[-1]
    if re.match(r"qwen3-vl(?:$|[:-])|deepseek", name):
        return NORM1000
    return NORM1000 if "gemini" in s else PIXELS


def grid_to_px(value: int, size: int) -> int:
    v = max(0, min(GRID - 1, value))
    return max(0, min(size - 1, int(v / GRID * size)))


# how to press -> (the command, what comes after the point)
HOW = {"click": ("click", ""), "double": ("double", ""), "right": ("click", " right"), "move": ("move", "")}


class ModelGrounder:
    """Ask a vision model for one `click X Y` line on the newest frame (Freefall ProviderGrounder).
    client_fn() returns an Anthropic-compatible client (providers.get_client)."""
    name = "model"

    def __init__(self, spec: str, client_fn: Callable[[], Any], max_presses: int = MAX_PRESSES):
        if ":" not in spec:
            raise PointerError("pointer.model must be vendor:model, for example openrouter:google/gemini-3.1-flash-lite")
        self.spec = spec
        self.model = spec.split(":", 1)[1]
        self.client_fn = client_fn
        self.space = model_space(spec)
        self.calls = 0

    def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        grid = self.space == NORM1000
        units = (f"on a 0-{GRID} grid (0 0 top-left, {GRID} {GRID} bottom-right)" if grid
                 else f"in screenshot pixels (the screenshot is {frame.width}x{frame.height})")
        prompt = (f"Click the center of: {target}.\n"
                  f'Reply with exactly one line `click X Y` {units}, or `say "not found"` if it is not visible.')
        self.calls += 1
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
            if verb in ("click", "move") and "x" in a:
                x, y = a["x"], a["y"]
                if grid:
                    x, y = grid_to_px(x, frame.width), grid_to_px(y, frame.height)
                if 0 <= x < frame.width and 0 <= y < frame.height:
                    return x, y
        return None

    def point(self, instruction: str, *, frames, dispatch: Callable[[str], bool],
              should_stop: Callable[[], bool] = lambda: False, stop_after_press: bool = False, how: str = "click") -> PointResult:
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
        res.first_press_ms = (time.perf_counter() - t0) * 1000 if line.split()[0] in PRESSES else None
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
    images = images or QuartzImages()
    box = parse_box(str(p.get("guard_box") or ""))
    if g == "dexter":
        if key_fn is None:
            key_fn = provider_keys.api_key
        return DexterPointer(pointer_url(str(p.get("url") or ""), bool(p.get("allow_cleartext"))),
                             key=key_fn("dexter"), max_seconds=float(p.get("max_seconds") or MAX_SECONDS),
                             max_presses=int(p.get("max_presses") or MAX_PRESSES), guard=make_guard(box, images),
                             images=images)
    if g == "model":
        spec = str(p.get("model") or "")
        if client_fn is None:
            def client_fn(s):
                vendor, _, model = s.partition(":")
                return providers.get_client(vendor, model=model)
        return ModelGrounder(spec, lambda: client_fn(spec), max_presses=int(p.get("max_presses") or MAX_PRESSES))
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
            out.append(f"{'needs a spoken yes' if needs else 'refused'}: {line} ({exc})")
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
    stop = should_stop or (lambda: bool(getattr(getattr(brain, "nova", None), "interrupt", None)
                                        and brain.nova.interrupt.is_set()))
    log: list[str] = []
    frames = frames or ScreenFrames(brain.computer.screenshot, getattr(p, "images", None))
    dispatch = gated_dispatch(brain.computer, getattr(brain, "action_context", None), dry_run=dry_run, log=log,
                              should_stop=stop)
    res = p.point(instruction, frames=frames, dispatch=dispatch, should_stop=stop, stop_after_press=dry_run, how=how)
    return res, log


def run_point_tool(brain, inp: dict, user_name: str = "the user") -> str:
    """Handler for the `point` tool. Same user-turn rule as act."""
    if not getattr(brain, "turn_from_user", False):
        return f"Refused: this turn did not come from {user_name}."
    instruction = str((inp or {}).get("instruction") or "").strip()
    if not instruction:
        return "point needs an instruction, like 'Click the Apply button'."
    try:
        res, log = run_point(brain, instruction, how=str(inp.get("how") or "click"))
    except PointerError as exc:
        return f"The pointer lane is not set up: {exc}"
    tail = "; ".join(log[-6:])
    if any(x.startswith("needs a spoken yes") for x in log):
        return (f"Stopped: that click needs a spoken yes from {user_name}. Use see and act on the element instead, "
                f"which can ask. {tail}")
    return f"{res.summary()}. {tail}".strip()
