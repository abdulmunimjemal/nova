"""Nova's own hands: the model's computer use toolset (computer_toolset_20260801) on the real Mac.

Screens are captured in-process (about 100 ms) and mouse and keyboard events are posted with
Quartz from Nova's own process, so there is no second agent and no extra model in the loop.
Coordinates are in the pixel space of the screenshots Nova returns, for one target monitor at a
time (the one the user is working on, unless switched).

Needs Accessibility (to post events) and Screen Recording for the Nova app.
"""
from __future__ import annotations

import time

import Quartz
from Foundation import NSMutableData

from novakit.hands import appnames
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import kblayout
from novakit.hands import keynames
from novakit.hands import mousefields
from novakit.hands.displays import displays as _displays
from novakit.hands.displays import image_block
from novakit.core import user as user_profile

EVENT_TAG = 0x4E4F5641       # "NOVA" in kCGEventSourceUserData of every event Nova posts (inputs.EVENT_TAG)
MAX_WAIT_S = 10.0            # Freefall commands.py MAX_WAIT_MS
MAX_EDGE = 1456              # screenshot long edge: sharp enough to click, small enough to be fast
# The key code of each modifier flag, for pressing the modifiers of a chord as keys.
MOD_KEYCODES = {keynames.SHIFT: 56, keynames.CONTROL: 59, keynames.OPTION: 58, keynames.CMD: 55}


def can_post_events() -> bool:
    return bool(Quartz.CGPreflightPostEventAccess())


def request_post_events():
    """Shows the macOS prompt and lists Nova under Accessibility."""
    try:
        Quartz.CGRequestPostEventAccess()
    except Exception:
        pass


def _jpeg(cgimage, w, h, quality=0.7) -> bytes:
    cs = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, cs, Quartz.kCGImageAlphaNoneSkipLast)
    Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationMedium)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), cgimage)
    small = Quartz.CGBitmapContextCreateImage(ctx)
    data = NSMutableData.data()
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    Quartz.CGImageDestinationAddImage(dest, small, {Quartz.kCGImageDestinationLossyCompressionQuality: quality})
    Quartz.CGImageDestinationFinalize(dest)
    return bytes(data)


def front_window() -> dict:
    """The frontmost app and its frontmost normal window: app, pid, title, display_id, bounds (points)."""
    try:
        app = apps.front_running()
        pid, name = int(app.processIdentifier()), appnames.plain(app.localizedName())
    except Exception:
        return {}
    info = {"app": name, "pid": pid, "title": "", "display_id": None}
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowOwnerPID") != pid or w.get("kCGWindowLayer", 1) != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        if b.get("Width", 0) < 80 or b.get("Height", 0) < 60:
            continue
        cx, cy = b["X"] + b["Width"] / 2, b["Y"] + b["Height"] / 2
        for d in _displays():
            if d["x"] <= cx < d["x"] + d["w"] and d["y"] <= cy < d["y"] + d["h"]:
                info["display_id"] = d["id"]
                info["display_index"] = d["index"]
        info["title"] = w.get("kCGWindowName") or ""
        info["bounds"] = b
        break
    return info



try:
    from novakit.hands import takeover as _takeover
except Exception:
    _takeover = None

_KINDS = {Quartz.kCGEventKeyDown: "key", Quartz.kCGEventKeyUp: "key", Quartz.kCGEventFlagsChanged: "modifier",
          Quartz.kCGEventLeftMouseDown: "click", Quartz.kCGEventLeftMouseUp: "click",
          Quartz.kCGEventRightMouseDown: "click", Quartz.kCGEventRightMouseUp: "click",
          Quartz.kCGEventOtherMouseDown: "click", Quartz.kCGEventOtherMouseUp: "click",
          Quartz.kCGEventMouseMoved: "move", Quartz.kCGEventLeftMouseDragged: "drag", Quartz.kCGEventScrollWheel: "scroll"}


def _note(ev):
    """Tell the takeover watch this event was Nova's own, so it is not mistaken for the user."""
    if _takeover is None:
        return
    try:
        kind = _KINDS.get(Quartz.CGEventGetType(ev), "key")
        p = Quartz.CGEventGetLocation(ev)
        _takeover.note_posted(kind, (p.x, p.y))
    except Exception:
        pass


class ActionError(Exception):
    pass


NO_DISPLAY = {"id": 0, "index": 1, "name": "display 1", "main": True, "x": 0.0, "y": 0.0, "w": 1920.0, "h": 1080.0}


class Computer:
    """One target monitor at a time. All coordinates in and out are screenshot pixels of that monitor."""

    def __init__(self, safety=None):
        self.display = None
        self.scale = 1.0          # screenshot pixels per point
        self.safety = safety      # optional callable(name, inp, ctx) -> dict(verdict, reason)
        self.last_post = 0.0
        self.target(None)

    # ------------------------------------------------------------ monitor and geometry
    def target(self, index: int | None):
        """Choose the monitor by index (1 = main), or None for the main one."""
        ds = _displays() or [NO_DISPLAY]      # none reported (screen locked or asleep): start anyway, read again later
        d = next((x for x in ds if x["index"] == index), None) if index else None
        self.display = d or next((x for x in ds if x["main"]), ds[0])
        self.scale = min(1.0 * MAX_EDGE / max(self.display["w"], self.display["h"]), 2.0)
        return self.display

    def target_display_id(self, display_id: int):
        for d in _displays():
            if d["id"] == display_id:
                return self.target(d["index"])
        return self.target(None)

    @property
    def size(self):
        return int(round(self.display["w"] * self.scale)), int(round(self.display["h"] * self.scale))

    def to_global(self, xy):
        x, y = float(xy[0]), float(xy[1])
        w, h = self.size
        if not (-2 <= x <= w + 2 and -2 <= y <= h + 2):
            raise ActionError(f"Coordinate {xy} is outside the screenshot ({w}x{h}).")
        return Quartz.CGPointMake(self.display["x"] + x / self.scale, self.display["y"] + y / self.scale)

    def from_global(self, p):
        return (int(round((p.x - self.display["x"]) * self.scale)), int(round((p.y - self.display["y"]) * self.scale)))

    # ------------------------------------------------------------ seeing
    def screenshot(self) -> bytes:
        img = Quartz.CGDisplayCreateImage(self.display["id"])
        if img is None:
            raise ActionError("Could not capture the screen (Screen Recording permission?).")
        w, h = self.size
        return _jpeg(img, w, h)

    def others(self) -> list[Computer]:
        """One for every monitor but the one worked on."""
        out = []
        for d in _displays():
            if d["id"] != self.display["id"]:
                out.append(Computer())
                out[-1].target(d["index"])
        return out

    def zoom(self, region) -> bytes:
        x0, y0, x1, y1 = [float(v) for v in region]
        if x1 <= x0 or y1 <= y0:
            raise ActionError("zoom region must be [x0, y0, x1, y1] with x1 > x0 and y1 > y0.")
        s = self.scale
        rect = Quartz.CGRectMake(x0 / s, y0 / s, (x1 - x0) / s, (y1 - y0) / s)   # display-local points
        img = Quartz.CGDisplayCreateImageForRect(self.display["id"], rect)
        if img is None:
            raise ActionError("Could not capture that region.")
        pw, ph = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img)
        f = min(1.0, MAX_EDGE / max(pw, ph))
        return _jpeg(img, max(1, int(pw * f)), max(1, int(ph * f)), quality=0.8)

    # ------------------------------------------------------------ low-level events
    def _post(self, ev):
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, EVENT_TAG)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        self.last_post = time.time()
        _note(ev)

    @staticmethod
    def _flags(text) -> int:
        """The modifier flags of "cmd+shift" (any names keynames knows)."""
        flags = 0
        for part in str(text or "").replace(" ", "").split("+"):
            if part:
                k = keynames.normalize_key(part)
                if k not in keynames.MODIFIERS:
                    raise ActionError(f"Unknown modifier {part!r}.")
                flags |= keynames.MODIFIER_FLAGS[k]
        return flags

    def _mods_down(self, flags, down: bool):
        for mask, code in MOD_KEYCODES.items():
            if flags & mask:
                ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
                Quartz.CGEventSetFlags(ev, flags if down else 0)
                self._post(ev)

    def _mouse(self, kind, point, button=Quartz.kCGMouseButtonLeft, clicks=1, flags=0):
        ev = Quartz.CGEventCreateMouseEvent(None, kind, point, button)
        mousefields.fill(ev, clicks)
        if flags:
            Quartz.CGEventSetFlags(ev, flags)
        self._post(ev)

    def click(self, xy=None, button="left", clicks=1, mods=None):
        p = self.to_global(xy) if xy is not None else Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        flags = self._flags(mods)
        btn, down, up = {
            "left": (Quartz.kCGMouseButtonLeft, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp),
            "right": (Quartz.kCGMouseButtonRight, Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp),
            "middle": (Quartz.kCGMouseButtonCenter, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp),
        }[button]
        self._mouse(Quartz.kCGEventMouseMoved, p)
        time.sleep(0.02)
        if flags:
            self._mods_down(flags, True)
        for n in range(1, clicks + 1):
            self._mouse(down, p, btn, n, flags)
            self._mouse(up, p, btn, n, flags)
            time.sleep(0.03)
        if flags:
            self._mods_down(flags, False)

    def move(self, xy):
        self._mouse(Quartz.kCGEventMouseMoved, self.to_global(xy))

    def drag(self, start, end, mods=None):
        a, b = self.to_global(start), self.to_global(end)
        flags = self._flags(mods)
        self._mouse(Quartz.kCGEventMouseMoved, a)
        self._mouse(Quartz.kCGEventLeftMouseDown, a, flags=flags)
        steps = 12
        for i in range(1, steps + 1):
            p = Quartz.CGPointMake(a.x + (b.x - a.x) * i / steps, a.y + (b.y - a.y) * i / steps)
            self._mouse(Quartz.kCGEventLeftMouseDragged, p, flags=flags)
            time.sleep(0.01)
        self._mouse(Quartz.kCGEventLeftMouseUp, b, flags=flags)

    def button(self, down: bool):
        p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        self._mouse(Quartz.kCGEventLeftMouseDown if down else Quartz.kCGEventLeftMouseUp, p)

    def scroll(self, direction, amount=3, xy=None, mods=None):
        if xy is not None:
            self.move(xy)
            time.sleep(0.02)
        n = max(1, min(int(amount or 3), 50)) * 3          # lines
        dy = {"up": n, "down": -n}.get(direction, 0)
        dx = {"left": n, "right": -n}.get(direction, 0)
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, dy, dx)
        flags = self._flags(mods)
        if flags:
            Quartz.CGEventSetFlags(ev, flags)
        self._post(ev)

    def key(self, combo: str, repeat=1, hold_s=0.0):
        """A key or chord, lenient names (keynames: symbols, right-side modifiers, cmd++), key codes
        from the active keyboard layout (kblayout), so cmd+a stays cmd+a on AZERTY."""
        if not str(combo or "").strip():
            raise ActionError("Empty key.")
        keys = keynames.parse_combo(str(combo))
        if keys is None:
            raise ActionError(f"Unknown key {combo!r}.")
        mods = [k for k in keys if k in keynames.MODIFIERS]
        mains = [k for k in keys if k not in keynames.MODIFIERS]
        flags = keynames.flags_for(mods[:-1] if not mains else mods)
        if not mains:                       # a bare modifier press, e.g. "shift"
            code = keynames.KEY_CODES[mods[-1]]
        else:
            got = kblayout.stroke(mains[-1])
            if got is None:
                raise ActionError(f"Unknown key {combo!r}.")
            code, extra = got
            flags |= extra
        for _ in range(max(1, min(int(repeat or 1), 100))):
            if flags:
                self._mods_down(flags, True)
            down = Quartz.CGEventCreateKeyboardEvent(None, code, True)
            Quartz.CGEventSetFlags(down, flags)
            self._post(down)
            if hold_s:
                time.sleep(hold_s)
            up = Quartz.CGEventCreateKeyboardEvent(None, code, False)
            Quartz.CGEventSetFlags(up, flags)
            self._post(up)
            if flags:
                self._mods_down(flags, False)
            time.sleep(0.01)

    def type_text(self, text: str, check=None):
        """Unicode keystrokes (any layout). check: called between chunks; it raises to stop mid-typing
        (the user took over, Esc twice), so a long text never keeps typing over the user."""
        if ax.secure_input_on():
            raise ActionError(user_profile.fill("Refused: a password field is focused. {User} types passwords "
                                                "themselves."))
        for line_i, line in enumerate(str(text).split("\n")):
            if line_i:
                if check:
                    check()
                self.key("return")
            for cell_i, cell in enumerate(line.split("\t")):
                if cell_i:                      # a real Tab key: a spreadsheet moves to the next cell, a form to
                    if check:                   # the next field (a Unicode tab lands in the cell as text)
                        check()
                    self.key("tab")
                self._type_run(cell, check)

    def _type_run(self, line: str, check=None):
        """Unicode keystrokes for text with no line breaks or tabs."""
        units = line.encode("utf-16-le")
        for i in range(0, len(units), 40):                 # 20 UTF-16 units per event
            if check:
                check()
            chunk = units[i:i + 40].decode("utf-16-le", errors="ignore")
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                Quartz.CGEventKeyboardSetUnicodeString(ev, len(chunk.encode("utf-16-le")) // 2, chunk)
                self._post(ev)
            time.sleep(0.008)

    def scroll_front(self, direction, amount=3):
        """Scroll the front window: at the pointer if it is over that window, else at its centre."""
        p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        b = (front_window() or {}).get("bounds")
        if b and not (b["X"] <= p.x < b["X"] + b["Width"] and b["Y"] <= p.y < b["Y"] + b["Height"]):
            p = Quartz.CGPointMake(b["X"] + b["Width"] / 2, b["Y"] + b["Height"] / 2)
            self._mouse(Quartz.kCGEventMouseMoved, p)
            time.sleep(0.02)
        n = max(1, min(round(float(amount) * 3), 180))     # notches of 3 lines; "a little more" halves them
        dy = {"up": n, "down": -n}.get(direction, 0)
        dx = {"left": n, "right": -n}.get(direction, 0)
        self._post(Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, dy, dx))

    def scroll_front_pages(self, pages: float, fraction: float = 0.85):
        """Scroll the front window by pages (down > 0): a page is 85% of the window height, so a little
        context stays (Freefall instant PAGE_FRACTION), sent as exact pixels."""
        p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        b = (front_window() or {}).get("bounds")
        if not b:
            raise ActionError("No front window to scroll.")
        if not (b["X"] <= p.x < b["X"] + b["Width"] and b["Y"] <= p.y < b["Y"] + b["Height"]):
            p = Quartz.CGPointMake(b["X"] + b["Width"] / 2, b["Y"] + b["Height"] / 2)
            self._mouse(Quartz.kCGEventMouseMoved, p)
            time.sleep(0.02)
        dy = int(round(b["Height"] * fraction * float(pages)))
        if not dy:
            return
        self._post(Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, -dy))

    def cursor(self):
        return self.from_global(Quartz.CGEventGetLocation(Quartz.CGEventCreate(None)))

    # ------------------------------------------------------------ the toolset
    def run(self, name: str, inp: dict, ctx_fn=None) -> list | str:
        """Run one member action. Returns tool_result content. Raises ActionError on failure."""
        if name not in ("screenshot", "zoom", "cursor_position", "wait") and not can_post_events():
            request_post_events()
            raise ActionError("Nova needs Accessibility permission to use the mouse and keyboard. "
                              "I opened the prompt: switch Nova on in System Settings, Privacy and Security, Accessibility.")
        if self.safety and name not in ("screenshot", "zoom", "cursor_position", "wait", "mouse_move"):
            verdict = self.safety(name, inp, ctx_fn() if ctx_fn else {})
            if verdict and verdict.get("verdict") == "block":
                raise ActionError(f"Refused: {verdict.get('reason')}")
            if verdict and verdict.get("verdict") == "ask":
                raise NeedsApproval(verdict.get("reason") or "this step has consequences")
        if name == "screenshot":
            return [image_block(self.screenshot())]
        if name == "zoom":
            return [image_block(self.zoom(inp["region"]))]
        if name in ("left_click", "right_click", "middle_click", "double_click", "triple_click"):
            btn = {"right_click": "right", "middle_click": "middle"}.get(name, "left")
            clicks = {"double_click": 2, "triple_click": 3}.get(name, 1)
            self.click(inp.get("coordinate"), btn, clicks, inp.get("text"))
        elif name == "left_click_drag":
            self.drag(inp["start_coordinate"], inp["coordinate"], inp.get("text"))
        elif name == "mouse_move":
            self.move(inp["coordinate"])
        elif name == "left_mouse_down":
            self.button(True)
        elif name == "left_mouse_up":
            self.button(False)
        elif name == "cursor_position":
            x, y = self.cursor()
            return f"X={x}, Y={y}"
        elif name == "scroll":
            self.scroll(inp.get("scroll_direction", "down"), inp.get("scroll_amount", 3), inp.get("coordinate"),
                        inp.get("text"))
        elif name == "type":
            self.type_text(inp.get("text", ""))
        elif name == "key":
            self.key(inp.get("text", ""), inp.get("repeat", 1))
        elif name == "hold_key":
            self.key(inp.get("text", ""), 1, min(float(inp.get("duration", 0.5)), 10.0))
        elif name == "wait":
            time.sleep(max(0.0, min(float(inp.get("duration", 1)), MAX_WAIT_S)))
        else:
            raise ActionError(f"Unknown action {name}.")
        return "OK"


class NeedsApproval(ActionError):
    """The safety check wants the user's spoken yes before this action."""
