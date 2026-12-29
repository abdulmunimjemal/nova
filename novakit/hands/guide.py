"""Guide mode: "show me how to X". Nova teaches instead of doing it.

The model plans steps from the current view (element ids from FastHands.see). For each step Nova draws a
tight box around the control with the companion overlay, says the line, and waits until the user does it,
then moves on. Nothing here posts input, activates apps or changes a page: it only reads (Accessibility,
page JavaScript, the HID idle counters in takeover.py and the pointer position).

    g = Guide(companion=companion, say=say, on_done=report)
    g.start([{"id": "w12", "say": "Click Settings", "expect": "click"}, ...])
    g.status(); g.stop()
"""
from __future__ import annotations

import json
import re
import threading
import textwrap
import time
from collections import deque
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axtable
from novakit.hands import webpage
from novakit.hands import takeover

EXPECTS = ("click", "type", "any")
ID_RE = re.compile(r"^[ew]\d{1,6}$")
MAX_STEPS = 12
HIGHLIGHT_SECONDS = 30.0  # the companion's cap; the box is redrawn before it fades
REDRAW_EVERY = 25.0
CLICK_SLACK = 4.0  # points around the frame that still count as "on it"
ARROW_FROM = 90.0  # an arrow from the pointer to the control when the pointer is at least this far from it (points)
ARROW_GAP = 16.0   # the arrow starts this far from the pointer, so it never hides it


def arrow_to(box: dict, pointer) -> tuple[float, float, float, float] | None:
    """An arrow from beside the pointer to the nearest edge of the box, or None when the pointer is near it or unknown."""
    if not pointer:
        return None
    px, py = float(pointer[0]), float(pointer[1])
    ex = min(max(px, box["x"]), box["x"] + box["w"])
    ey = min(max(py, box["y"]), box["y"] + box["h"])
    dist = ((ex - px) ** 2 + (ey - py) ** 2) ** 0.5
    if dist < ARROW_FROM:
        return None
    k = ARROW_GAP / dist
    return px + (ex - px) * k, py + (ey - py) * k, ex, ey


_JS_PROBE = r"""
(() => { const e = __novaById('%ID%'); if (!e) return 'null';
  const r = e.getBoundingClientRect(), t = (e.getAttribute('type') || '').toLowerCase();
  let v = null;
  if (e.isContentEditable) v = (e.innerText || '').slice(0, 2000);
  else if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName)) v = t === 'password' ? '#' + e.value.length : e.value.slice(0, 2000);
  const l = Math.max(r.left, 0), tp = Math.max(r.top, 0);
  const w = Math.min(r.right, innerWidth) - l, h = Math.min(r.bottom, innerHeight) - tp;
  return JSON.stringify({rect: w > 0 && h > 0 ? {l, t: tp, w, h} : null, iw: innerWidth, ih: innerHeight,
    ow: outerWidth, oh: outerHeight, sx: screenX, sy: screenY, dpr: devicePixelRatio, url: location.href,
    focused: document.activeElement === e || e.contains(document.activeElement), value: v}); })()
"""


class LiveReaders:
    """Reads the real screen for Guide. Never posts input, never activates an app. A probe is
    {"frame": {x, y, w, h} or None when off screen, "focused": bool, "value": str, or None when unreadable
    (password fields), "location": page address or window title}; a probe of None means the element is gone."""

    pointer = staticmethod(takeover.pointer)
    mark = staticmethod(takeover.mark)

    @staticmethod
    def active_since(t: float) -> bool:
        """A key, click, scroll, drag or modifier after t; plain pointer motion does not count."""
        a = takeover.activity(t)
        return a is not None and a["kind"] != "move"

    def resolve(self, i: str):
        if i.startswith("e"):  # Accessibility ids expire after seconds; the element they name does not
            got = axtable.lookup(i)
            return ("ax", got[0]) if got else None
        return ("web", i) if self.probe(("web", i)) is not None else None

    def probe(self, h) -> dict | None:
        return self._ax(h[1]) if h[0] == "ax" else self._web(h[1])

    def _ax(self, el) -> dict | None:
        d = ax.attrs(el)
        if not d or d.get("AXRole") is None:
            return None
        f, win = ax.frame_of(d), ax.attr(el, "AXWindow")
        return {"frame": f if f and f["w"] >= 1 and f["h"] >= 1 else None, "focused": bool(ax.attr(el, "AXFocused")),
                "value": None if ax.is_secure(ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole")))
                else ax.as_text(ax.attr(el, "AXValue")),
                "location": ax.as_text(ax.attr(win, "AXTitle")) if win is not None else None}

    def _web(self, i: str) -> dict | None:
        try:
            m = json.loads(webpage.chrome_js(_JS_PROBE.replace("%ID%", i)))
        except Exception:
            return None
        if not m:
            return None
        win = None
        try:  # the front Chrome window, the one chrome_js runs in
            pid = apps.app_pid(webpage.CHROME)
            w = ax.attr(ax.app_element(pid), "AXFocusedWindow") if pid else None
            win = ax.frame_of(ax.attrs(w)) if w is not None else None
        except Exception:
            pass
        frame = webpage.web_to_screen(m["rect"], m, win) if m.get("rect") else None
        return {"frame": frame, "focused": bool(m.get("focused")), "value": m.get("value"), "location": m.get("url")}

    @staticmethod
    def last_input(kind: str) -> float | None:
        """time.monotonic() of the user's last mouse button down ("click") or key down ("key")."""
        types = takeover._INSTANT.get(kind)
        if not types:
            return None
        return time.monotonic() - min(takeover._since(et) for et in types)


def _inside(f: dict, p, slack: float = CLICK_SLACK) -> bool:
    return f["x"] - slack <= p[0] <= f["x"] + f["w"] + slack and f["y"] - slack <= p[1] <= f["y"] + f["h"] + slack


def _moved(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return a is not b
    return any(abs(a[k] - b[k]) > 1 for k in ("x", "y", "w", "h"))


class Guide:
    """Walks the user through steps one at a time in a background thread. See module docstring."""

    def __init__(self, hands=None, companion=None, say=None, readers=None, *, clock=time.monotonic, sleep=None,
                 poll=0.15, step_timeout=120.0, max_wait=300.0, type_settle=1.5, pad=0.0, between=0.4,
                 on_done=None):
        # hands is not used: Guide only reads (the runtime still passes it first).
        self.companion = companion
        self.say = say or (lambda text: None)
        self.readers = readers or LiveReaders()
        self.clock, self._sleep = clock, sleep
        self.poll, self.step_timeout, self.max_wait = poll, step_timeout, max_wait
        self.type_settle, self.between = type_settle, between
        self.pad = max(0.0, min(float(pad), 4.0))  # the companion already draws 4 pt outside the frame
        self.on_done = on_done                     # callable(result dict); not called after stop()
        self._ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._state = {"running": False, "step": 0, "total": 0, "state": "idle", "say": "", "result": None}

    # ------------------------------------------------------------ public API
    def start(self, steps, done_say: str = "That's it.", quiet: bool = False) -> str:
        """Check the steps, resolve every element now (ids expire fast), then guide in the background.
        quiet: only pointing at something; however it ends, nobody is told (no turn of the model's).
        Returns a short line for the model: "Guiding N steps..." or "Error: ..."."""
        if not isinstance(steps, list) or not steps:
            return "Error: steps must be a non-empty list."
        if len(steps) > MAX_STEPS:
            return f"Error: at most {MAX_STEPS} steps; guide the first part, then look again."
        clean = []
        for n, s in enumerate(steps, 1):
            s = s if isinstance(s, dict) else {}
            i, expect = str(s.get("id") or ""), str(s.get("expect") or "click")
            if i and not ID_RE.match(i):
                return f"Error: step {n} id {i!r} is not an element id from see."
            if expect not in EXPECTS:
                return f"Error: step {n} expect must be click, type or any."
            if expect == "click" and not i:
                return f"Error: step {n} needs an id to click."
            say = " ".join(str(s.get("say") or "").split()) or "Next step."
            clean.append({"id": i, "say": say, "expect": expect, "text": " ".join(str(s.get("text") or "").split()),
                          "label": str(s.get("label") or "") or self._short(say), "nudge": str(s.get("nudge") or "")})
        self.stop()
        handles = []
        for n, s in enumerate(clean, 1):
            h = self.readers.resolve(s["id"]) if s["id"] else None
            if s["id"] and h is None:
                return f"Error: step {n} ({s['id']}) is not on screen now. Look again and plan from the new view."
            handles.append(h)
        ev = self._ev = threading.Event()
        self._set(ev, running=True, step=0, total=len(clean), state="starting", say="", result=None)
        self._quiet = quiet
        self._thread = threading.Thread(target=self._run, args=(clean, handles, done_say, ev),
                                        name="nova-guide", daemon=True)
        self._thread.start()
        return (f"Guiding {len(clean)} steps. The user does each one; you will hear back when it ends. "
                "Do not act on the screen meanwhile.")

    def stop(self) -> dict:
        """Cancel now and clear the overlay. on_done is not called for a stop."""
        ev, t = self._ev, self._thread
        ev.set()
        self._clear()
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(1.0)
            self._clear()
        with self._lock:
            st = self._state
            if st["running"]:
                st.update(running=False, state="stopped", result={"status": "stopped", "step": st["step"],
                                                                  "total": st["total"], "reason": "Guide stopped."})
        return self.status()

    def status(self) -> dict:
        """{"running", "step" (1-based, 0 before the first), "total", "state", "say", "result"}."""
        with self._lock:
            return dict(self._state)

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    # ------------------------------------------------------------ the walk
    def _run(self, steps, handles, done_say, ev):
        n = len(steps)
        for k, (s, h) in enumerate(zip(steps, handles), 1):
            self._set(ev, step=k, state="waiting", say=s["say"])
            try:
                outcome = self._step(s, h, ev)
            except Exception as e:  # a reader failed hard: end cleanly, never leave the box up
                outcome = "error:" + str(e)[:120]
            if ev.is_set():
                return
            if outcome != "done":
                return self._finish(ev, outcome, k, n, s)
            if k < n:
                self._wait(ev, self.between)
        self._finish(ev, "done", n, n, None, done_say)

    def _finish(self, ev, outcome, k, n, s, done_say=""):
        self._clear()
        s = s or {}
        reasons = {"done": f"The user did all {n} steps.",
                   "vanished": f"Step {k} ({s.get('id')}) is gone from the screen: the view changed. Look again and, "
                               "if needed, start a new guide from the new view.",
                   "timeout": f"The user did not do step {k} ({s.get('say')!r}) in {int(self.max_wait)} s, so the "
                              "guide stopped."}
        status = outcome if outcome in reasons else "error"
        result = {"status": status, "step": k, "total": n,
                  "reason": reasons.get(outcome) or f"Step {k} could not be followed ({outcome[6:]})."}
        if outcome == "done" and done_say:
            self.say(done_say)
        if not self._set(ev, running=False, state=status, result=result):
            return
        try:
            self.on_done and not getattr(self, "_quiet", False) and self.on_done(result)
        except Exception:
            pass

    def _step(self, s, h, ev) -> str:  # noqa: C901
        """Highlight, speak, then poll until the user does it. Returns done, vanished, timeout or stopped."""
        r, expect = self.readers, s["expect"]
        t0, m = self.clock(), r.mark()
        p0 = r.probe(h) if h is not None else {}
        if p0 is None:
            return "vanished"
        frame, base_val, base_loc, was_focused = p0.get("frame"), p0.get("value"), p0.get("location"), p0.get("focused")
        shown, shown_at = self._show(frame, s, ev), t0
        self.say(s["say"])
        last_click = max(t0, r.last_input("click") or t0) if expect == "click" else t0
        clicked, trail = False, deque(maxlen=40)
        last_val, val_at, changed, nudged = base_val, t0, False, False
        while not ev.is_set():
            self._wait(ev, self.poll)
            if ev.is_set():
                break
            t = self.clock()
            trail.append((t, r.pointer()))
            if expect == "any" and r.active_since(m):
                return "done"
            if expect == "click":
                lc = r.last_input("click")
                if lc is not None and lc > last_click + 0.02:
                    last_click, clicked = lc, True
                    if frame and self._clicked_on(frame, trail, lc):
                        return "done"
            p = r.probe(h) if h is not None else {}
            if p is None:  # gone: after their click or typing that is the page moving on, else the plan is stale
                return "done" if clicked or changed else "vanished"
            if expect == "click" and ((p.get("focused") and not was_focused) or
                                      (clicked and p.get("location") != base_loc)):
                return "done"
            if expect == "type":
                v = p.get("value")
                if v is None:  # unreadable (password) or no element: their keystrokes, then a pause
                    lk = r.last_input("key")
                    if lk is not None and lk > t0 and t - lk >= self.type_settle:
                        return "done"
                else:
                    if v != last_val:
                        last_val, val_at = v, t
                    changed = changed or v != base_val  # sticky: a chat box empties itself on Enter
                    hint = s["text"].lower()
                    if changed and (t - val_at >= self.type_settle or (hint and hint in v.lower() and t - val_at >= 0.4)):
                        return "done"
            nf = p.get("frame", frame)
            if _moved(nf, shown) or (nf and t - shown_at >= REDRAW_EVERY):
                shown, shown_at = self._show(nf, s, ev), t
            frame = nf
            if t - t0 >= self.max_wait:
                return "timeout"
            if t - t0 >= self.step_timeout and not nudged:
                nudged = True
                self.say(s["nudge"] or f"Take your time. {s['say']}")
        return "stopped"

    def _clicked_on(self, frame, trail, lc) -> bool:
        """Was the pointer on the control when the button went down? The counters say when, the pointer
        samples taken around that moment say where."""
        near = [p for (t, p) in trail if lc - 0.05 <= t <= lc + self.poll + 0.25] or [trail[-1][1]]
        return any(p is not None and _inside(frame, p) for p in near)

    # ------------------------------------------------------------ helpers
    def _show(self, f, s, ev):
        """Box the control tightly; with no frame (scrolled out of view) take the old box away."""
        if not self.companion or ev.is_set():
            return f
        p = self.pad
        try:
            if f is None:
                self.companion.clear()
            else:
                self.companion.highlight(f["x"] - p, f["y"] - p, f["w"] + 2 * p, f["h"] + 2 * p, s["label"],
                                         seconds=HIGHLIGHT_SECONDS)
                line = arrow_to({"x": f["x"] - p, "y": f["y"] - p, "w": f["w"] + 2 * p, "h": f["h"] + 2 * p},
                                self.readers.pointer())
                if line:
                    self.companion.arrow(*line, seconds=HIGHLIGHT_SECONDS)
        except Exception:
            pass
        return f

    def _clear(self):
        try:
            self.companion and (self.companion.clear(), self.companion.hide())
        except Exception:
            pass

    def _wait(self, ev, dt):
        self._sleep(dt) if self._sleep is not None else ev.wait(dt)

    def _set(self, ev, **kw) -> bool:
        """Update the state, unless this run was replaced or stopped meanwhile."""
        with self._lock:
            if ev is not self._ev or (ev.is_set() and kw.get("running") is not True):
                return False
            self._state.update(kw)
            return True

    @staticmethod
    def _short(say: str, limit: int = 28) -> str:
        """A label from the spoken line: whole words up to `limit` characters."""
        return textwrap.shorten(say, limit, placeholder="") or say[:limit]


# ------------------------------------------------------------ guide mode never acts (Freefall GUIDE_VERBS)
# In Guide mode Freefall accepts only its show verbs (answer, the drawing verbs, point, inspect, done) and
# refuses every acting command in code. Nova's version: while a guide runs, or for the rest of the request
# that started one (Brain.guide_turn), or while the hands' input mode is guide, these tools are refused
# whatever the model writes. Reading (see, look, recent_activity) and showing (draw, show_answer, guide)
# stay allowed.
GUIDE_REFUSAL = ("Refused: guide mode never acts. Show it with a draw line (point, box or arrow) and let the user "
                 "do it.")
# point is the pointer lane (a grounding model clicks), not the draw tool's point line, which only shows.
ACTING_TOOLS = {"act", "open_app", "open_url", "point", "hover", "copy_region", "shell"}
BROWSER_READS = {"list_tabs"}


def refuses(name: str, inp: dict | None) -> str | None:
    """The refusal for a tool call in guide mode, or None when the call only reads or shows."""
    inp = inp if isinstance(inp, dict) else {}
    if name in ACTING_TOOLS:
        return GUIDE_REFUSAL
    if name == "spotlight" and inp.get("open"):
        return GUIDE_REFUSAL + " (spotlight may search, not open)"
    if name == "browser" and str(inp.get("action") or "") not in BROWSER_READS:
        return GUIDE_REFUSAL + " (browser may only list tabs)"
    if name == "draw" and inp.get("in_app"):
        return GUIDE_REFUSAL + " (draw on the overlay, not in the app)"
    return None


def show(drawer, answer: str = "", marks=None, turn=None) -> str:
    """Freefall's Guide answer: the written answer card first, then up to 6 marks (draw lines: box, arrow,
    step, point ...) pointing at where to look. Nothing is clicked."""
    if drawer is None:
        return "Drawing is not available."
    out = []
    marks = [str(m) for m in (marks or []) if str(m).strip()]
    if str(answer or "").strip():
        out.append(drawer.answer(str(answer), turn=turn, guide=True))
    if marks:
        out.append(drawer.run(marks, guide=True, turn=turn))
    return "\n".join(out) or "Nothing to show: give an answer, marks or both."


def zoom(hands, x, y, w, h):
    """Freefall inspect inside Guide: the region of the last look (pixels) upscaled up to 4x to 640 px, plus
    the accessibility chain at its centre. Returns tool content (text and the picture) for the model."""
    if hands is None or not hasattr(hands, "inspect"):
        return "Zoom is not available."
    try:
        x, y, w, h = (float(v) for v in (x, y, w, h))
    except (TypeError, ValueError):
        return "zoom needs x, y, w and h in pixels of the last look."
    if w < 4 or h < 4:
        return "zoom needs a region of at least 4 x 4 pixels."
    text, img = hands.inspect(x, y, w, h)
    return [{"type": "text", "text": text}] + ([img] if img else [])
