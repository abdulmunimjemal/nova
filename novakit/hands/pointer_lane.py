"""Pointer lane gestures: what the grounding model's actions mean as command lines, and a command line as a computer action."""
from __future__ import annotations

from dataclasses import dataclass, field
from novakit.hands import actgrammar
from novakit.hands.pointer_wire import Rect


PRESSES = ("click", "double", "drag", "scroll")
MOVE_MIN_PX = 3            # smaller moves are not worth a command
DRAG_MIN_PX = 4            # a hold released closer than this is a click
SCROLL_PX = 40             # one wheel line in Freefall's scroll grammar


# ------------------------------------------------------------------ gestures (Freefall gestures.py)
@dataclass(frozen=True)
class Gesture:
    kind: str        # move | hold | release | click | double | right | scroll
    x: float         # 0..1 of the capture
    y: float
    ticks: int = 0   # scroll: + up, - down (wheel lines)


def _presses(down: list[bool], before: bool = False) -> int:
    """How many times a button went down over a run of samples."""
    return sum(1 for was, now in zip([before, *down[:-1]], down) if now and not was)


def classify(rows, held: bool, button_threshold: float = 0.5, scroll_threshold: float = 0.5,
             scroll_gain: float = 1.0) -> Gesture:
    """The gesture one step's rows perform, given whether left was held before."""
    x, y = rows[-1][0], rows[-1][1]
    left = [r[2] > button_threshold for r in rows]
    if any(r[3] > button_threshold for r in rows):
        return Gesture("right", x, y)
    scroll = sum(r[4] for r in rows if abs(r[4]) >= scroll_threshold) * scroll_gain
    if scroll:
        return Gesture("scroll", x, y, int(scroll) or (1 if scroll > 0 else -1))
    presses = _presses(left, held)
    if presses >= 2:
        return Gesture("double", x, y)
    if all(left):
        return Gesture("hold", x, y)
    if held:
        return Gesture("release", x, y)
    if left[0] or presses:
        return Gesture("click", x, y)
    return Gesture("move", x, y)


def presses_twice(rows, threshold: float = 0.5) -> bool:
    """A double click in these rows: wait for the whole step before asking again."""
    return any(_presses([r[column] >= threshold for r in rows]) >= 2 for column in (2, 3))


def to_px(x: float, y: float, capture: Rect) -> tuple[int, int]:
    """0..1 of the capture to frame pixels (same rule as Dexter's own client)."""
    px = round(capture.x + min(max(x, 0.0), 1.0) * capture.w)
    py = round(capture.y + min(max(y, 0.0), 1.0) * capture.h)
    return min(px, capture.x + capture.w - 1), min(py, capture.y + capture.h - 1)


@dataclass
class Lane:
    """Gestures to command lines, keeping the hold and the last commanded point. A hold is never sent as a raw
    button press: it becomes one `drag` when Dexter lets go (or a `click` when it did not move), so a run that
    stops mid-hold leaves no button down."""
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
            self.hold_from = self.hold_from or (x, y)
        elif g.kind == "release":
            sx, sy = self.hold_from or (x, y)
            self.hold_from = None
            out.append(f"click {sx} {sy}" if abs(sx - x) + abs(sy - y) < DRAG_MIN_PX else f"drag {sx} {sy} {x} {y}")
        else:
            self.hold_from = None      # Dexter changed its mind: nothing was pressed
            if g.kind == "move":
                last = self.cursor
                if last is not None and abs(last[0] - x) + abs(last[1] - y) < MOVE_MIN_PX:
                    return out
                out.append(f"move {x} {y}")
            elif g.kind == "scroll":
                out.append(f"scroll {x} {y} 0 {-g.ticks * SCROLL_PX}")
            elif g.kind == "right":
                out.append(f"click {x} {y} right")
            else:                      # click, double
                out.append(f"{g.kind} {x} {y}")
        self.cursor = (x, y)
        self.sent.extend(out)
        return out


# ------------------------------------------------------------------ command lines -> Nova computer actions
def parse_line(line: str) -> tuple[str, dict]:
    """One command line, read with the hands' line grammar (actgrammar) -> (verb, args). verb is the step's
    `do` and args the step itself; `point` gives {"instruction"} and say, done and note give {"text": ""}.
    Raises ValueError for a line that is not a command, or a malformed one."""
    step = actgrammar.parse_line(str(line or ""))
    if isinstance(step, actgrammar.Problem):
        raise ValueError(str(step))
    if not step:
        raise ValueError(f"unknown command {str(line or '').strip()[:40]!r}")
    if step["do"] == "point":
        return "point", {"instruction": step["target"]}
    if step["do"] == "noop":
        return step["said"], {"text": ""}
    return step["do"], step


def line_to_action(line: str) -> tuple[str, dict] | None:
    """A command line -> (computer.run action, input), or None for lines that run nothing (point, say, done).
    Coordinates are pixels of Nova's screenshot (computer.screenshot), the space computer.run uses.
    Raises ValueError for a line the pointer lane cannot run (element ids, keys held, apps opened...)."""
    verb, s = parse_line(line)
    if verb in ("point", "say", "done", "note"):
        return None
    if "id" in s:
        raise ValueError(f"{verb} on an element id is an act step, not a pointer line")
    xy = [round(s["x"]), round(s["y"])] if "x" in s and "y" in s else None
    if verb == "move":
        return "mouse_move", {"coordinate": xy}
    if verb == "click" and not s.get("mods"):
        name = {"right": "right_click", "middle": "middle_click"}.get(s["button"])
        return name or {1: "left_click", 2: "double_click", 3: "triple_click"}[int(s["count"])], {"coordinate": xy}
    if verb == "drag":
        return "left_click_drag", {"start_coordinate": xy, "coordinate": [round(s["x2"]), round(s["y2"])]}
    if verb == "scroll" and xy is not None:
        dx, dy = s["dx"], s["dy"]
        direction = ("down" if dy > 0 else "up") if abs(dy) >= abs(dx) else ("right" if dx > 0 else "left")
        amount = max(1, round(max(abs(dx), abs(dy)) / SCROLL_PX))
        return "scroll", {"coordinate": xy, "scroll_direction": direction, "scroll_amount": amount}
    if verb == "type":
        return "type", {"text": s["text"]}
    if verb == "key":
        return "key", {"text": s["keys"]}
    if verb == "wait":
        return "wait", {"duration": s["ms"] / 1000}
    raise ValueError(f"{verb} is not a pointer line (move, click, double, drag, scroll X Y DX DY, type, press, wait)")
