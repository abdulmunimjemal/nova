"""What one batch of act() steps shares while it runs: the app being worked in, the input it goes through, the log the
model gets back. act_run.py runs the steps; each kind of step is a function in act_web.py, act_app.py, act_keys.py or
act_pixels.py that takes (run, step) and returns how the batch goes on:

    STOP   the batch ends here (the last log line says why)
    NEXT   on to the next step at once
    None   done: on to the next step after a short pause, so the app can react
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from novakit.hands import appnames
from novakit.hands import apps
from novakit.hands import inputs
from novakit.hands import stepclock
from novakit.hands import webpage

STOP, NEXT = "stop", "next"
REACT_S = 1.0          # a step's effect shows on screen within this, or it shows nothing worth waiting for
STILL_S = 0.15         # no change for this long and the screen has settled (the watcher looks 20 times a second then)
SETTLE_CAP_S = 4.0     # a page or a window that keeps moving is not waited for longer
SHORT_WAIT_S = 3.0     # a wait up to this long is for the screen to answer; a longer one (a download, a timer) is real
CLICK_STEPS = {"click", "click_xy", "point", "double_click", "right_click", "middle_click", "triple_click"}
MUTATING = {"click", "type", "key", "scroll", "focus", "select", "menu", "click_xy", "draw", "drag",
            "double_click", "right_click", "window", "insert", "paste_text", "react"}     # steps that can change the screen


@dataclass
class Step:
    """One step as the model wrote it, and what Nova found for it. fields keeps every key the model gave."""
    fields: dict
    do: str
    target: str                 # the id it acts on: "w12" on a page, "e7" in an app, "" for the focus or the screen
    found: tuple | None = None  # (AX element, attributes) behind an app id
    el: dict | None = None      # that element as axread.describe says it
    pid: int | None = None      # the app that gets the step

    def get(self, key: str, default=None):
        return self.fields.get(key, default)

    def update(self, **fields):
        """Change fields on a copy: the model's own step stays as it is (an approval is matched on it)."""
        self.fields = {**self.fields, **fields}

    @property
    def name(self) -> str:
        return self.do.replace("_", " ")

    @property
    def title(self) -> str | None:
        return (self.el or {}).get("title")

    @property
    def and_return(self) -> str:
        return " and pressed return" if self.get("submit") else ""


class ActRun:
    """The state of one batch. `hands` is the FastHands it belongs to."""

    def __init__(self, hands, app: str):
        self.hands = hands
        self.app = app                  # the app act() was given, "" for the one being worked in
        self.mode = hands.mode
        self.dry = hands.mode == "dry_run"
        self.log: list[str] = []
        self.broke_at: int | None = None  # the index of the step the batch ended at (a failed step or an early stop)
        self.why = ""                   # step_failed or no_change, for the attempt ledger
        self.read_hash: str | None = None   # hash of the text view read after step read_after (act_expect.py)
        self.read_after = -2
        self.broke = False              # a step broke off or did not do what it should (ActResult status "failed")
        self.computer = None            # real keys through the keyboard (Drive)
        self.input = None               # inputs.Input: the mouse, held keys, and keys under them
        self.t_mark = None              # the user's input after this moment stops the batch
        self.named = None               # pid of `app`
        self.work_pid = None            # the app the steps go to; an id or an opened app moves it
        self.expect_pid = None          # Drive: the app brought forward; another app in front stops it
        self.opened_here = False        # an open step ran in this batch
        self.pixel_ok = True            # the last look image still shows the screen
        self.clicking = False           # the step going on now is a click step (counted in hands.clicks)
        self.selection = None           # a verified select-all (Background), used by the next type
        self.typed: list = []           # (id, text, replace, read): re-checked when the batch ends
        self.url0 = None                # the page's address before the steps: a new one is waited for
        self.web_frames: dict = {}      # page id -> screen frame, for Nova's own cursor
        self._web_steps: list = []      # page steps not sent yet: the page runs them in one go

    # ------------------------------------------------ the log
    def stop(self, line: str) -> str:
        self.log.append(line)
        self.broke = True
        return STOP

    def miss(self, line: str) -> None:
        """A step that did not work, and the batch goes on."""
        self.log.append(line)
        self.broke = True

    def next(self, line: str) -> str:
        self.log.append(line)
        return NEXT

    # ------------------------------------------------ the input
    def new_input(self, pid):
        """Input to another app from now on (Background); what was held is let go first."""
        self.input = self.fresh_input(pid)

    def fresh_input(self, pid):
        self.input.release_all()
        fresh = inputs.Input(self.mode, pid=pid, check=self.hands._checker(self.t_mark))
        self.hands._live_input = fresh
        return fresh

    def in_background_to(self, pid) -> bool:
        """Background input has to move to this app, and nothing is held that would be let go."""
        return self.input.pid != pid and self.input.held.empty and self.mode == "background"

    # ------------------------------------------------ waiting for the screen
    @property
    def acted_at(self) -> float | None:
        """When the last step that can change the screen went out, until it is waited for. Kept on the hands, so a
        step streamed in the next batch of the same act call still waits for it."""
        return getattr(self.hands, "acted_at", None)

    @acted_at.setter
    def acted_at(self, t: float | None):
        self.hands.acted_at = t

    def stepped(self, t: float) -> None:
        """A step that can change the screen went out at t: what follows waits for it, and the screen task counts
        the change it brings as expected (verify.watch_replan), however long the batch runs."""
        self.acted_at = t
        stepclock.mark(self.hands, "acted", t)
        note = getattr(self.hands, "stepped", None)
        if note is not None:
            note()

    def until_still(self, react_s: float = REACT_S, cap_s: float = SETTLE_CAP_S, blind_s: float = 0.2) -> None:
        """After a step that can change the screen: wait until the screen has answered it and stopped moving, and a
        page that is loading has loaded, so what comes next finds what the step brought up and not what was there
        before. Goes on at once when nothing ran since the last wait. Without a screen watcher (private mode, no
        capture) it pauses blind_s instead."""
        self.flush_web()
        t, self.acted_at = self.acted_at, None
        if t is None or self.dry:
            return
        hands, end = self.hands, t + cap_s
        changed = hands.changed_since
        seen = changed(t, react_s) if changed is not None else None
        if seen:
            stepclock.mark(hands, "reacted")
        if seen is None:
            hands._sleep(blind_s, self.t_mark)
        while seen and time.monotonic() < end and changed(time.monotonic() - STILL_S):
            hands._sleep(0.03, self.t_mark)
        while hands.last_mode == "web" and time.monotonic() < end and page_loading():
            hands._sleep(0.08, self.t_mark)
        stepclock.mark(hands, "still")

    # ------------------------------------------------ page steps
    def queue_web(self, step: dict):
        self._web_steps.append(step)

    def flush_web(self):
        """Let the page run the steps queued so far."""
        steps, hands = self._web_steps, self.hands
        if not steps:
            return
        hands.barrier()
        if self.dry:
            self.log.extend(f"would {w.get('do')} {w.get('id') or ''}".strip() for w in steps)
        else:
            sent = time.monotonic()
            got = webpage.web_act(list(steps))
            self.log.extend(got)
            said = [str(r) for w, r in zip(steps, got) if w.get("do") in CLICK_STEPS]
            hands.clicks[0] += len(said)
            hands.clicks[1] += sum("clicked" not in r for r in said)
            hands.clicked_at = sent if steps[-1].get("do") in CLICK_STEPS else None
            if any(w.get("do") in MUTATING for w in steps):
                self.stepped(sent)
        steps.clear()

    # ------------------------------------------------ checking what was typed
    def clobbered(self) -> list[str]:
        """One line for each field that no longer shows what was typed into it earlier in the batch."""
        out = []
        for field, text, replace, read in self.typed:
            try:
                shown = normal_text(read())
            except Exception:
                continue                         # the page moved on (a submit): nothing left to check
            want = normal_text(text)
            if shown and not shows(shown, want, replace):
                out.append(f"CHECK FAILED: {field} now shows {shown[:60]!r}, expected {want[:60]!r}; fix it")
        return out


def page_loading() -> bool:
    try:
        return webpage.web_js_allowed() and webpage.chrome_js("document.readyState") == "loading"
    except Exception:
        return False


def normal_text(t) -> str:
    return " ".join(str(t or "").replace("\u00a0", " ").split())


def shows(shown: str, want: str, replace: bool) -> bool:
    """The field holds the text: all of it, or at its end when older text was kept."""
    return shown == want if replace else shown.endswith(want)


def wait_typed(read, text: str, replace: bool, timeout: float = 1.5) -> tuple[bool, str]:
    """Keystrokes are queued; moving focus early sends the rest elsewhere. Wait until the field shows the text."""
    want = normal_text(text)
    t = time.time()
    v = ""
    while time.time() - t < timeout:
        try:
            v = normal_text(read())
        except Exception:
            v = ""
        if shows(v, want, replace):
            return True, v
        time.sleep(0.015)
    return False, v


def centre(f: dict) -> tuple[float, float]:
    return f["x"] + f["w"] / 2, f["y"] + f["h"] / 2


def app_to_read(run: ActRun) -> str:
    """The app act() was given, or the one the steps went to when another is in front ("" is the front app)."""
    if not run.app and run.work_pid and run.work_pid != apps.front_app().get("pid"):
        a = apps.running(run.work_pid)
        return appnames.plain(a.localizedName()) if a else ""
    return run.app
