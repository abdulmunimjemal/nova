"""Nova's fast hands: read the screen as text, act on elements by name.

Instead of screenshot -> guess pixels -> screenshot (slow, and imprecise), Nova reads the front
app's real controls through macOS Accessibility (axtable.py, ported from Freefall) and, for Chrome tabs,
the web page itself through JavaScript (webpage.py). Actions target elements by id, run in a batch, and the
result comes back as a fresh text view, so the model never waits on images unless a task is truly
visual. Most actions use Accessibility directly and do not move the user's pointer.

FastHands is put together from mixins: seeing.py (see, described targets, pieces of the screen), step_gate.py (the
safety check of each step) and stopping.py (Esc twice, the user taking over). act() hands its steps to act_run.py.
"""
from __future__ import annotations

import json
import time

import Quartz as Q

from novakit.hands import act_run
from novakit.hands import actgrammar
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axact
from novakit.hands import axmatch
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import computer
from novakit.hands import inputs
from novakit.hands import mousefields
from novakit.hands import webpage
from novakit.hands.seeing import SeeingMixin
from novakit.hands.step_gate import StepGateMixin
from novakit.hands.stopping import StoppingMixin

CLICK_SHOWS_S = 0.15    # how long keys wait for the click before them to show something


def _mouse_event(kind, x: float, y: float):
    """Post one left-button mouse event at a global point, noted as Nova's own for the takeover check."""
    ev = Q.CGEventCreateMouseEvent(None, kind, Q.CGPointMake(x, y), Q.kCGMouseButtonLeft)
    mousefields.fill(ev, 1)
    Q.CGEventPost(Q.kCGHIDEventTap, ev)
    computer._note(ev)


def real_click(x: float, y: float):
    """A real click at a global point (top-left origin points). The pointer goes back where it was."""
    back = Q.CGEventGetLocation(Q.CGEventCreate(None))
    for kind in (Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp):
        _mouse_event(kind, x, y)
        time.sleep(0.006)
    _mouse_event(Q.kCGEventMouseMoved, back.x, back.y)


class FastHands(SeeingMixin, StepGateMixin, StoppingMixin):
    """see() reads an app as text with element ids; act() runs steps on those ids exactly."""

    def __init__(self, safety=None, companion=None, web_only=False):
        self.safety = safety            # callable(name, inp, ctx) -> {"verdict": allow|ask|block, "reason"}
        self.companion = companion      # overlay.companion_client.Companion or None
        self.last_mode = None
        self.last_pid = None             # the app the last view was read from
        self.last_app = ""               # and its name
        self.web_only = web_only         # test bench: a headless page, no real input
        self.downloads = None            # the folder downloads arrive in (the app sets it): act says what came
        self.mode = "drive"              # input mode: drive, background, dry_run, guide (settings hands.input_mode)
        self.tolerance = "standard"      # how much pointer drift counts as the user taking over
        self.coord_space = "auto"        # pixels, norm1000, or auto (by model name)
        self.model_name = ""
        self.restrict_clicks = True      # Drive: refuse pixel clicks that land on another app's window
        self.resume_after_takeover = False
        self.esc_silences = True
        self.screen = None               # the Computer whose look image pixel steps are measured on
        self.pointer_lane = None         # hook: callable(description) -> (gx, gy) from a grounding model, or None
        self.on_kill: list = []          # callables run when Esc is pressed twice
        self.on_escape: list = []        # callables run on any Esc (silence speech)
        self.extra_images: list = []     # inspect results for the act tool to return
        self.task_key = None             # one clipboard notice per task
        self._clipboard_told: set = set()
        self.killed_at = 0.0
        self.stopped_at = 0.0
        self.last_look_at = 0.0
        self._run_started = 0.0
        self._live_input = None          # the inputs.Input of the run going on now
        self._last_hid = 0.0             # when real keystrokes or clicks were last queued
        self.changed_since = None        # hook: callable(t, seconds) -> did the screen change after t (None: cannot tell)
        self.clicked_at = None           # when the last click went out, while no other step followed it
        self.acted_at = None             # when the last step that can change the screen went out (act_state.until_still)
        self.stepped = None              # hook: callable() when a step that can change the screen went out
        self.click_step = None           # the last click step
        self.missed_click = None         # the click step that missed, once keys after it were held back
        self.clicks = [0, 0]             # click steps that ran, and those that failed (clickstats.py)
        self.watch = None                # the kill switch; Nova starts it with start_watch() (tests never do)

    def configure(self, cfg: dict | None):
        """Apply the hands settings (novakit/settings "hands"): input mode, pointer tolerance, coordinate grid,
        click restriction, task limits, Esc behaviour."""
        cfg = cfg or {}
        self.mode = inputs.normalize_mode(cfg.get("input_mode", self.mode))
        self.tolerance = str(cfg.get("pointer_tolerance", self.tolerance) or "standard")
        self.coord_space = str(cfg.get("coordinate_space", self.coord_space) or "auto")
        self.restrict_clicks = bool(cfg.get("restrict_clicks_to_app", self.restrict_clicks))
        self.resume_after_takeover = bool(cfg.get("resume_after_takeover", self.resume_after_takeover))
        if self.watch is not None:
            self.watch.enabled = bool(cfg.get("esc_twice_stops", True))
        self.esc_silences = bool(cfg.get("esc_silences_speech", self.esc_silences))

    def note_look(self):
        """The look tool just took a screenshot: pixel steps are measured on it from now."""
        self.last_look_at = time.monotonic()

    # ---------------------------------------------------- showing where Nova acts
    def _show(self, f: dict | None, kind="click", label=None):
        c = self.companion
        if not (c and f):
            return
        try:
            x, y = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
            if kind == "type":
                c.typing(f["x"] + min(12, f["w"] / 2), y)
            else:
                c.point(x, y, label)
                c.click_pulse(x, y)
        except Exception:
            pass

    # ---------------------------------------------------- clicking and focus
    def click_id(self, i: str, label=None) -> str:
        """Press an element exactly: its own press action (pointer untouched), else a click at its exact centre."""
        f = axtable.frame_of(i)
        self._show(f, "click", label)
        if axact.press(i):
            return "pressed"
        if not f:
            return ""
        real_click(f["x"] + f["w"] / 2, f["y"] + f["h"] / 2)
        return "clicked its centre"

    def click_name(self, query: str) -> str | None:
        """Instant "click <name>": the front app's best matching element, only when the match is clear.
        Returns what was clicked, or None so the model handles it."""
        front = apps.front_app()
        pid = front.get("pid")
        if not pid:
            return None
        ax.enable_web_ax(pid)
        uniq = axtable.find(query, pid, limit=4)
        if not uniq or uniq[0]["score"] < 0.75:
            return None
        if len(uniq) > 1 and uniq[1]["score"] >= uniq[0]["score"] - 0.05 and \
                (uniq[1].get("title") or "").lower() != (uniq[0].get("title") or "").lower():
            return None                       # two different things match equally: let the model decide
        best = uniq[0]
        named = set()
        for w in axmatch.words(query):
            named |= axmatch.ROLE_WORDS.get(w, set())
        if named and best.get("role") not in named:
            return None                       # "the Search button" but the best match is a field: the model looks
        got = axtable.lookup(best["id"])
        try:
            self._check("click", {}, axread.describe(got[0]) if got else best)
        except computer.ActionError:
            return None                       # anything risky goes through the model and a spoken yes
        how = self.click_id(best["id"], best.get("title"))
        return f"{best.get('title') or query} ({how})" if how else None

    def focus_field(self, i: str) -> bool:
        """Give a field the keyboard focus and check it really has it (keystrokes go wherever focus is)."""
        got = axtable.lookup(i)
        if not got:
            return False
        apps.bring_forward(got[0])
        if not ax.set_attr(got[0], "AXFocused", True):
            self.click_id(i)
        for _ in range(10):
            try:
                cur = ax.attr(ax.app_element(ax.pid_of(got[0]) or 0), "AXFocusedUIElement")
                if cur is not None and (ax.A.CFEqual(cur, got[0]) or ax.A.CFEqual(ax.attr(cur, "AXParent"), got[0])):
                    return True
            except Exception:
                pass
            time.sleep(0.02)
        self.click_id(i)                      # last try: a real click on the field's exact centre
        time.sleep(0.05)
        return True

    def front(self, pid):
        """Live, like the user: bring the app being worked in to the front (Drive mode only)."""
        if not pid or self.mode != "drive" or apps.front_app().get("pid") == pid:
            return
        ra = apps.running(pid)
        if ra is not None:
            ra.activateWithOptions_(2)
            for _ in range(25):
                if apps.front_app().get("pid") == pid:
                    return
                time.sleep(0.02)
            apps.raise_app(pid)            # macOS refuses activation of a running app for a background caller
            for _ in range(25):
                if apps.front_app().get("pid") == pid:
                    break
                time.sleep(0.02)

    # ---------------------------------------------------- waiting for the right moment
    def _hid(self):
        """Note that real keystrokes or clicks were just queued."""
        self._last_hid = time.time()

    def barrier(self, min_gap: float = 0.06):
        """Before an instant action (Accessibility or page script) that follows queued keystrokes: let them land
        first, or the instant action overtakes them (focus moves early, a button is pressed before the text is in)."""
        gap = time.time() - self._last_hid
        if gap < min_gap:
            time.sleep(min_gap - gap)

    def _click_missed(self, pid) -> bool:
        """The click just before these keys changed nothing on screen and no text field has the focus: it missed, and
        the keys would land somewhere else. Waits only when both look that way; False when the screen cannot tell."""
        t, changed = self.clicked_at, self.changed_since
        if t is None or changed is None or self.web_only or self.mode == "dry_run":
            return False
        try:
            if changed(t, 0) or (axread.focused_element(pid) or {}).get("role") in ax.TEXT_ROLES:
                return False
            if self.last_mode == "web" and webpage.web_js_allowed() and webpage.text_has_focus():
                return False
            return changed(t, CLICK_SHOWS_S) is False
        except Exception:
            return False

    @staticmethod
    def settle(url0=None):
        """After acting: if the page starts loading a new address, wait for it (up to about 2 s)."""
        if url0 is None:
            time.sleep(0.2)
            return
        t = time.time()
        changed = False
        while time.time() - t < 2.0:
            try:
                href, state = json.loads(webpage.chrome_js("JSON.stringify([location.href, document.readyState])"))
            except Exception:
                time.sleep(0.1)
                continue
            if href != url0:
                changed = True
            if changed and state == "complete":
                time.sleep(0.25)
                return
            if not changed and time.time() - t > 0.4:
                return
            time.sleep(0.08)

    # ---------------------------------------------------- acting
    def act(self, steps, app: str = "") -> str:
        """Run steps in order, in the input mode (Drive: live on screen, the app comes to the front,
        real keystrokes; Background: inside the app without the pointer; Dry run: plan only; Guide:
        never). Stops at once on Esc twice, and in Drive when the user takes the mouse or keyboard.
        Held keys and buttons are always let go at the end. ids starting with 'w' are web elements
        (page script), 'e' are app elements (Accessibility)."""
        steps, problems = actgrammar.normalize(steps)
        if problems:
            return ("Nothing ran: " + "; ".join(problems) + ". Fix those steps and send the batch again.")
        if not steps:
            return "Nothing ran: no steps."
        self._run_started = time.monotonic()
        if self.mode == "guide" and any(s.get("do") not in ("wait", "noop", "inspect") for s in steps):
            return "Refused: " + inputs.GUIDE_REFUSAL + "."
        if actgrammar.coordinate_space(self.coord_space, self.model_name) == actgrammar.NORM1000 and not self.web_only:
            try:
                W, H = self._look_computer().size
                steps = [actgrammar.step_to_pixels(s, W, H) if ("x" in s and s.get("do") != "window") else s
                         for s in steps]
            except Exception:
                pass
        self.extra_images = []
        run = act_run.ActRun(self, app)
        try:
            return act_run.run_batch(run, steps)
        except inputs.Stopped as e:
            self.stopped_at = time.monotonic()
            run.log.append(str(e))
            return self._stopped(run.log)
