"""Screen-task wiring for Nova's Brain (a mixin, so the Brain only calls in at a few places).

Brings Freefall's planning and verification, working tasks and notes, capture and privacy into Nova's direct
path (see/act tools): verify.TaskRun per exchange, streamed act steps (streamguard.py), the fast model for quick
judgments (novakit/brain/decide/decide.py), change-gated capture with private mode and hidden apps (capture.py), per-app notes
(novakit/brain/memory/app_notes.py), working tasks (worktasks.py), key and typed-text scrubbing (novakit/safety/redact.py) and the one-time "what
leaves your Mac" notice (novakit/safety/disclosure.py).
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time

from novakit.brain.memory import app_notes as app_notes_mod
from novakit.hands import actgrammar
from novakit.hands import app_tips
from novakit.hands import capture as capture_mod
from novakit.brain.decide import decide as decide_mod
from novakit.safety import disclosure as disclosure_mod
from novakit.safety import redact
from novakit.hands import streamguard
from novakit.hands import verify as verify_mod
from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.hands.act_state import SHORT_WAIT_S
from novakit.hands.displays import screen_layout
from novakit.hands import worktasks as worktasks_mod
from novakit import settings
from novakit.brain.decide import heard_gate
from novakit.brain.decide import road as road_mod
from novakit.brain import think as think_mod
from novakit.hands import apps
from novakit.hands import axmenu
from novakit.hands import clickstats
from novakit.hands import computer
from novakit.hands import computer as computer_mod
from novakit.platform.mac.notify import notify

SCREEN_TOOLS = {"see", "act", "look", "open_app", "browser", "open_url", "spotlight", "guide", "hover", "inspect",
                "copy_region", "point", "take_screenshot"}
JUST_MOVED_S = 20               # an app that begins to record this soon after Nova acted in it does so for Nova's work
HOLD_TOOLS = {"act", "open_app", "browser", "open_url", "spotlight"}    # wait for the early done check
LASTING_TOOLS = {"send_draft", "ask_agent", "agent_action"}     # send or hand work off: never mid-sentence
FAILURE_SPOKEN = {"timeout", "max_rounds", "stuck", "refused", "unverified", "no_frame"}
_SAID_CACHE: dict = {}


def _said_re(who: str | None = None):
    """The label said_block puts on the user's own words ("Sam said out loud: ..."), for the current name."""
    who = user_profile.fill("{User}", who)
    rx = _SAID_CACHE.get(who)
    if rx is None:
        rx = _SAID_CACHE[who] = re.compile(r"^" + re.escape(who) + r" (?:(?:called you by name and )?said out loud(?: \(without your name\))?|typed in Nova's command box): ", re.S)
    return rx
_APP_HEAD = re.compile(r"^(?:App: (?P<app>.*?) \| window: |Chrome page: )", re.M)


def _tool(name, description, props=None, required=None):
    return {"name": name, "description": description, "strict": False, "eager_input_streaming": True,
            "input_schema": {"type": "object", "properties": props or {}, "required": required or [],
                             "additionalProperties": False}}


PORT_TOOLS = [
    _tool("work_task", "Your own checklist for work you are doing (not the user's to-do list): one active item plus "
          "a queue, and short working notes on the active item that you see on every request (the last five). "
          "When a request has several parts (two or more things to do, a list, \"each of these\"), first call plan "
          "with every part as one item, in order, then work through them; you are not done until every item is "
          "done, and you will be reminded of what is left. plan (items: the list), add (text; activate=true to "
          "switch to it now), activate (id), done (id, optional text as the outcome; the next item becomes "
          "active), note (text: a fact you will need later, like where a file is or what step comes next; never "
          "what you typed), list, clear (the user dropped the rest).",
          {"action": {"type": "string", "enum": ["plan", "add", "activate", "done", "note", "list", "clear"]},
           "items": {"type": "array", "items": {"type": "string"}},
           "id": {"type": "integer"}, "text": {"type": "string"}, "activate": {"type": "boolean"}}, ["action"]),
    _tool("app_notes", "The user's notes for one app (\"in Mail, sign emails with Best, Sam\"): add (app, note: "
          "their own words, one line), remove (app, optional part of a note), list (app optional). They reach you "
          "only while that app is in use and never change the safety rules.",
          {"action": {"type": "string", "enum": ["add", "remove", "list"]}, "app": {"type": "string"},
           "note": {"type": "string"}}, ["action"]),
    _tool("privacy", "What leaves the Mac and the screen privacy settings: what_leaves (read it to the user), status "
          "(private mode, hidden apps, own windows, run logs). Change them with update_settings: "
          "capture.private_app (one app only, or off), capture.hidden_apps, capture.own_windows, privacy.run_logs.",
          {"action": {"type": "string", "enum": ["what_leaves", "status"]}}, ["action"]),
]
PORT_TOOL_NAMES = {t["name"] for t in PORT_TOOLS}


class GatedQueue(queue.Queue):
    """The sentence queue of a round whose speech waits for a quick check. `gate()` runs once, at the first
    read: True lets the round speak, False ends it silently (the stream is cancelled by the gate)."""

    def __init__(self, gate):
        super().__init__()
        self._gate, self._open = gate, None

    def get(self, block=True, timeout=None):
        if self._open is None:
            try:
                self._open = bool(self._gate())
            except Exception:
                self._open = True
        if not self._open:
            return None
        return super().get(block, timeout)


class QuietQueue(GatedQueue):
    """The sentence queue of a later round of a screen task (screen_tasks.narrate off): the round's words are
    held until its reply ends. A reply that goes on to act (tool use) was narration ("placing X in the corner")
    and is dropped; the closing reply is said. 18 Dec: playing a game, the user wants one line at the start, then
    play, then the result."""

    def __init__(self, gate, result: dict, log=None, push=None):
        super().__init__(gate or (lambda: True))
        self._result, self._log, self._held = result, log, None
        self._push = push                   # the closing reply -> True when it gives up and the task goes on instead

    def get(self, block=True, timeout=None):
        if self._held is None:
            items = []
            while True:
                x = super().get(True, None)
                if x is None:
                    break
                items.append(x)
            msg = self._result.get("message")
            words = [x for x in items if isinstance(x, str)]
            if words and msg is not None and getattr(msg, "stop_reason", "") == "tool_use":
                if self._log:
                    self._log(f"  (not said, narration during a task: {' '.join(words)[:120]})")
                items = [x for x in items if not isinstance(x, str)]   # markers (not words) still pass
            elif words and msg is not None and self._push is not None and self._push(" ".join(words)):
                self._result["pushed"] = True
                if self._log:
                    self._log(f"  (not said, it gave up too early: {' '.join(words)[:160]})")
                items = []
            self._held = items + [None]
        return self._held.pop(0) if self._held else None


def request_text(user_content) -> str:
    """The user's request in an exchange: their labelled words when present, else all text blocks."""
    texts = [b.get("text", "") for b in (user_content if isinstance(user_content, list) else [])
             if isinstance(b, dict) and b.get("type") == "text"]
    rx = _said_re()
    said = [t for t in texts if rx.match(t)]
    if said:
        return rx.sub("", said[-1]).strip()
    if isinstance(user_content, str):
        return user_content
    return " ".join(t for t in texts if not t.startswith("[context]"))[:1000]


def new_lines(before: str, now: str, most: int = 10) -> str:
    """What a view shows that the one before it did not, so an old message is not read as the answer to the last step.
    "" when it is another app or page, when nothing is new, or when most of it is."""
    (head, *old), (head2, *new) = [[re.sub(r"^[a-z]+\d+ ", "", ln.strip()) for ln in v.splitlines()] or [""] for v in (before, now)]
    if head != head2:
        return ""
    fresh = [ln for ln in new if ln and ln not in set(old)]
    return "; ".join(ln[:160] for ln in fresh) if len(fresh) <= most else ""


def view_app(view: str) -> str:
    m = _APP_HEAD.search(str(view or ""))
    if not m:
        return ""
    return m.group("app") or "Google Chrome"


def openrouter_claude(model: str) -> str:
    """OpenRouter's name for an Anthropic API model id ("claude-haiku-5-5" -> "anthropic/claude-haiku-5.5"), or ""."""
    m = re.fullmatch(r"(claude-[a-z]+)-(\d+)-(\d+)", (model or "").strip())
    return f"anthropic/{m.group(1)}-{m.group(2)}.{m.group(3)}" if m else ""


class ScreenRunMixin:
    run = None                  # verify.TaskRun of the exchange in progress
    stopped_at = None           # when the user last stopped an action (wall clock)
    notes_shown: set = frozenset()
    # ------------------------------------------------------------------ setup
    model_override: str | None = None       # the smart model, while it has the request
    road: road_mod.Ask | None = None        # how hard the request is, once the decider says
    refused_model = ""

    def _init_screen_run(self, log=print):
        self._srlog = log
        self.worktasks = worktasks_mod.TaskStore()
        self.app_notes = app_notes_mod.AppNotes()
        self.decider = decide_mod.FastDecider(lambda: self.keys.client, self.fast_model_id,
                                              timeout_s=self._fast_timeout(), log=log,
                                              vendor_fn=lambda: getattr(self.keys, "vendor", "anthropic"))
        self.capturer = capture_mod.Capturer(self.work_display, self._capture_cfg)
        self.run = None
        self.stopped_at = None
        self.notes_shown: set = set()
        self._shortcuts_told: set = set()       # (conversation, app): its shortcuts are in the history already
        self._scales: dict = {}
        self._work = {"at": 0.0, "d": None}
        comp = getattr(self, "computer", None)
        if comp is not None:                      # private mode and hidden apps apply to every screenshot
            inner, zoom = comp.screenshot, comp.zoom
            self._shot_inner = inner

            def screenshot():
                c = self._cfg("capture")
                if not (c.get("private_app") or c.get("hidden_apps")):
                    return inner()
                jpeg = self.screenshot_private()
                frames = getattr(self, "frames", None)
                if frames is not None:
                    try:
                        frames.record(jpeg, (comp.display or {}).get("id"), comp.size)
                    except Exception:
                        pass
                return jpeg

            def zoomed(region):
                c = self._cfg("capture")
                if c.get("private_app") or c.get("hidden_apps"):
                    raise computer_mod.ActionError("Zoom is off while private mode or hidden apps are on; use look.")
                return zoom(region)
            comp.screenshot, comp.zoom = screenshot, zoomed

    @property
    def last_view(self):
        return getattr(self, "_last_view", "")

    @last_view.setter
    def last_view(self, value):
        self._last_view = value
        self.last_view_t = time.time()
        look = getattr(self, "_look_ahead", None)
        if look is not None and value:
            look(value)                          # its controls are judged while the model reads it

    def _cfg(self, group: str) -> dict:
        try:
            return dict(self.settings.get().get(group) or {})
        except Exception:
            return {}

    def _fast_timeout(self) -> float:
        try:
            return float(self._cfg("fast_model").get("timeout_s") or decide_mod.TIMEOUT_S)
        except (TypeError, ValueError):
            return decide_mod.TIMEOUT_S

    def fast_model_id(self) -> str:
        """The fast model for quick judgments: the fast_model.model setting. On another provider, a default
        that provider does not serve falls back to the background model (the model stays swappable)."""
        m = str(self._cfg("fast_model").get("model") or decide_mod.DEFAULT_MODEL)
        vendor = getattr(getattr(self, "keys", None), "vendor", "anthropic")
        if vendor == "openrouter" and (alias := openrouter_claude(m)):
            return alias                                     # the same Claude model under OpenRouter's name
        if vendor != "anthropic" and m == decide_mod.DEFAULT_MODEL:
            s = self.settings.get()
            return str(s.get("background_model") or s.get("model") or m)
        return m

    # ------------------------------------------------------------------ displays
    def _scale(self, did) -> float:
        if did not in self._scales:
            try:
                import Quartz
                mode = Quartz.CGDisplayCopyDisplayMode(did)
                self._scales[did] = (Quartz.CGDisplayModeGetPixelWidth(mode) / Quartz.CGDisplayModeGetWidth(mode)
                                     if mode is not None and Quartz.CGDisplayModeGetWidth(mode) else 1.0)
            except Exception:
                self._scales[did] = 2.0
        return self._scales[did]

    def work_display(self) -> dict | None:
        """The display Nova is working on: the front window's (where its steps land), else the target monitor.
        Re-read at most twice a second (the capture loop asks four times a second)."""
        now = time.monotonic()
        if now - self._work["at"] < 0.5 and self._work["d"]:
            return self._work["d"]
        d = None
        try:
            fw = computer.front_window() or {}
            ds = computer._displays()
            d = next((x for x in ds if x["id"] == fw.get("display_id")), None) or self.computer.display
        except Exception:
            d = getattr(getattr(self, "computer", None), "display", None)
        if d:
            d = {**d, "scale": self._scale(d["id"])}
        self._work = {"at": now, "d": d}
        return d

    def pick_display(self, lay: dict) -> dict | None:
        """The monitor look and click_xy use: capture.display (pointer by default, as in Freefall)."""
        mode = str(self._cfg("capture").get("display") or "front")
        ptr = None
        try:
            import Quartz
            p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            ptr = (p.x, p.y)
        except Exception:
            pass
        act = (lay or {}).get("active") or {}
        return capture_mod.pick_display(mode, (lay or {}).get("displays") or [], ptr, act.get("id"))

    # ------------------------------------------------------------------ privacy
    def _capture_cfg(self) -> dict:
        """capture.* plus whether Nova's own drawings stay in frames (drawing.visible_to_model, default on)."""
        c = dict(self._cfg("capture"))
        c["keep_drawings"] = bool(self._cfg("drawing").get("visible_to_model", True))
        return c

    def private_why(self, app: str) -> str | None:
        c = self._cfg("capture")
        return capture_mod.allows_app(app, c.get("private_app") or "", c.get("hidden_apps") or [])

    def front_app_name(self) -> str:
        try:
            return str(apps.front_app().get("name") or "")
        except Exception:
            return ""

    def visible_layout(self, lay: dict) -> dict:
        """screen_layout without the windows of apps Nova may not read (private mode, hidden apps)."""
        c = self._cfg("capture")
        if not (c.get("private_app") or c.get("hidden_apps")):
            return lay
        lay = dict(lay)
        lay["windows"] = [w for w in lay.get("windows") or [] if not self.private_why(w[0])]
        return lay

    def private_view(self, view):
        """A text view, or None when it shows an app Nova may not read."""
        if not view:
            return view
        return None if self.private_why(view_app(view)) else view

    def on_other_monitors(self, app: str = "") -> str:
        """After reading one app: what is open on the other monitors, so that "not here" is not taken for "not there"."""
        lay = self.visible_layout(screen_layout())
        windows = [(f"{o}: {t}" if t else o, d, o) for o, t, d in lay.get("windows") or [] if d]
        here = next((d for _w, d, o in windows if o.lower() == app.lower()), None) or lay.get("active")
        there = [f"{w} (monitor {d['index']})" for w, d, _o in windows if here and d["index"] != here["index"]]
        return "\n\nOnly this app was read. Open on another monitor, which look shows: " + "; ".join(there) + "." if there else ""

    def other_monitors(self) -> list[tuple[int, bytes]]:
        """(number, picture) of every monitor but the one worked on, through the same privacy plan."""
        c, out = self._cfg("capture"), []
        for comp in self.computer.others():
            try:
                jpeg = self.screenshot_private(comp) if c.get("private_app") or c.get("hidden_apps") else comp.screenshot()
            except Exception as e:                    # nothing of it may be shown, or it cannot be captured now
                log(f"  (monitor {comp.display['index']} is not shown: {e})")
                continue
            out.append((comp.display["index"], jpeg))
        return out

    def screenshot_private(self, comp=None) -> bytes:
        """The look screenshot of the target monitor, or of `comp`'s, through the privacy plan (private mode fails closed)."""
        c, comp = self._cfg("capture"), comp or self.computer
        try:
            return capture_mod.screenshot(dict(comp.display), c, comp.size)
        except capture_mod.CaptureRefused:
            raise
        except Exception:
            if c.get("private_app"):
                raise capture_mod.CaptureRefused(f"Private mode: could not capture only {c['private_app']}, so "
                                                 "nothing is captured.")
            raise

    def disclose_once(self):
        if getattr(self, "_disclosed", False):
            return
        self._disclosed = True
        try:
            disclosure_mod.ensure_shown(self.store, notify, getattr(self.keys, "client", None),
                                        self.settings.get())
        except Exception:
            pass

    # ------------------------------------------------------------------ one exchange
    def begin_run(self, user_content) -> verify_mod.TaskRun:
        if self.run is not None:
            self.end_run()
        self._same_calls = {}
        cfg = self._cfg("screen_tasks")
        self.worktasks.session = str(getattr(self, "session_id", "") or "")
        self.worktasks.leave_old()
        self.run = verify_mod.TaskRun(
            request_text(user_content), cfg, decider=self.decider, capturer=self.capturer, log=self._srlog,
            run_logs=bool(self._cfg("privacy").get("run_logs")), app_state=lambda: self.last_view or "",
            same_elements=self._same_elements)
        self.run.before = [t for _n, t, *_ in getattr(self, "said", [])[:-1]][-3:]
        self.run.work_task = None
        self.run.checklist = False
        self.find_road()
        return self.run

    def find_road(self):
        """How hard the running request is (novakit/brain/decide/road.py): asked beside it, read by move_up."""
        ask = getattr(getattr(self, "nova", None), "ask_road", None)
        self.road = ask(self.run.request) if ask else None

    def _same_elements(self) -> bool:
        """The app's element table is what this round planned on (replan skips changes inside a video)."""
        before = self.last_view or ""
        try:
            now = self.fast.see(view_app(before) if "App: " in before[:5] else "")
        except Exception:
            return False
        lines = lambda v: [ln for ln in v.splitlines() if re.match(r"^[we]\d+ ", ln)]
        return bool(before) and lines(now) == lines(before)

    def extend_run(self, more: str):
        if self.run is not None and more:
            self.run.request = (self.run.request + " " + more)[:1000]
            self.find_road()                         # the longer request may be a harder one

    def round_cap(self) -> int:
        """The outer bound of one exchange; the real limits are in TaskRun.begin_round (rounds since progress)."""
        try:
            most = int(self._cfg("screen_tasks").get("max_rounds") or 0)
            return most * 50 + 1 if most > 0 else 10 ** 9       # no step limit (verify.TaskRun.recover ends loops)
        except (TypeError, ValueError):
            return 10 ** 9

    def side_speech_for_me(self, text: str) -> bool:
        """Speech heard while Nova works, without its name: for Nova only when the quick check says so. An unanswered check counts as for Nova."""
        run = self.run
        nova = getattr(self, "nova", None)
        said = (list(getattr(nova, "recent_said", []) or [""]) or [""])[-1]
        if heard_gate.just_asked(said, getattr(nova, "_said_at", 0.0)):
            return True                         # an answer to Nova's own question
        if not self._cfg("fast_model").get("addressed_check", True):
            return True
        task = run.request if run is not None else ""
        ctx = (f"Nova is working on: {task}\nNova last said: {said or '(nothing)'}\n"
               f"{user_profile.fill('{User}')} said: {text}")
        try:
            p = decide_mod.probability(self.decider, decide_mod.addressed_to_agent(), text=ctx,
                                       timeout_s=min(self._fast_timeout(), 3.0), log=self._srlog,
                                       state=heard_gate.state_for(nova, awake=True, user=user_profile.name()))
        except Exception:
            return True
        return p is None or p >= 0.5

    def checklist_left(self) -> str | None:
        """When the model ends while its checklist still has open items: a note that sends it on to the next
        one. None when there is nothing left, no checklist in this exchange, or it ended three times in a row
        without finishing an item (then the user hears what is left)."""
        run = self.run
        if run is None or not getattr(run, "checklist", False):
            return None
        try:
            left = self.worktasks.open_count()
            done = self.worktasks.done_count()
        except Exception:
            return None
        if left <= 0:
            return None
        if done == getattr(run, "nudged_at_done", None):
            run.nudges = getattr(run, "nudges", 0) + 1
        else:
            run.nudges, run.nudged_at_done = 1, done
        if run.nudges > 3:
            return None
        a = self.worktasks.active()
        nxt = f" Next: #{a.id} {a.title}." if a else ""
        return (f"[checklist] {left} item{'s' if left != 1 else ''} still open.{nxt} Carry on without asking; mark "
                "each done with work_task done. If an item cannot be done, mark it done with the reason and go on.")

    def move_up(self):
        """Before each request: the smart model takes over when the request is hard (router.mode live) or the task is
        getting nowhere, and keeps it to the end. The history goes along as it is: each model reads what it can of it,
        and only the prompt cache starts again, once."""
        mode = road_mod.config(self.settings)["mode"]
        if mode == "off" or self.model_override:
            return
        got = self.road.wait() if self.road is not None else None
        run = self.run
        stuck = run is not None and (run.recoveries >= road_mod.STUCK_AFTER or run.pushes > 0)
        if not (stuck or (mode == "live" and got and got["road"] == "hard")):
            return
        model = think_mod.stronger_model(self)
        if not model or model == self.refused_model:
            return
        self.model_override = model
        self._srlog(f"  (the smart model takes over: {'getting nowhere' if stuck else 'a hard request'})")

    def round_start(self) -> str | None:
        run = self.run
        ended = run.begin_round() if run is not None else None
        if ended is None:
            self.move_up()
        return ended

    def round_queue(self, first_round: bool, no_name: bool, said_last: str, cancel: threading.Event,
                    result: dict) -> queue.Queue:
        """The round's sentence queue. Speech waits for the early done check after an acting round, and, for
        speech heard without Nova's name, for the quick "is this for me?" check."""
        run = self.run
        early = run is not None and not first_round and run.early_start()
        addressed = None
        nova = getattr(self, "nova", None)
        if heard_gate.just_asked(said_last, getattr(nova, "_said_at", 0.0)):
            no_name = False                     # a reply to what Nova just said: the model judges it
        if first_round and no_name and self._cfg("fast_model").get("addressed_check", True) and run is not None:
            box = {"event": threading.Event(), "p": None}
            text = f"Nova last said: {said_last or '(nothing)'}\n{user_profile.fill('{User}')} said: {run.request}"
            try:                                # recent turns, awake, voice ID hint (novakit/brain/decide/heard_gate.py)
                hstate = heard_gate.state_for(nova, awake=True, user=user_profile.name()) if nova is not None else None
            except Exception:
                hstate = None

            def ask():
                try:
                    box["p"] = decide_mod.probability(self.decider, decide_mod.addressed_to_agent(), text=text,
                                                      timeout_s=min(self._fast_timeout(), 3.0), log=self._srlog,
                                                      state=hstate)
                finally:
                    box["event"].set()
            threading.Thread(target=ask, daemon=True, name="nova-addressed").start()
            addressed = result["addressed"] = box
        quiet = (run is not None and not first_round and (run.acted or getattr(run, "on_screen", False))
                 and not self._cfg("screen_tasks").get("narrate", False))
        if not early and addressed is None:
            return QuietQueue(None, result, log=self._srlog, push=self.push_on) if quiet else queue.Queue()

        def gate():
            if addressed is not None:
                addressed["event"].wait(3.5)
                p = addressed["p"]
                if p is not None and p < 0.5:          # clearly for someone else: stay quiet (Freefall voice.py)
                    result["not_addressed"] = p
                    cancel.set()
                    return False
            if early and not run.hold():
                result["early_done"] = True
                cancel.set()
                return False
            return True
        return QuietQueue(gate, result, log=self._srlog, push=self.push_on) if quiet else GatedQueue(gate)

    def watch_round(self, result: dict, cancel: threading.Event) -> threading.Event:
        stop = threading.Event()
        run = self.run
        if run is not None and run.acted:
            def stop_round():
                result["replan"] = True
                cancel.set()
            run.watch_replan(time.monotonic(), stop_round, stop)
        return stop

    def round_notes(self) -> list[dict]:
        """Feedback for the next request of this exchange (stuck warning, no change, not done yet)."""
        run = self.run
        fb = run.take_feedback() if run is not None else []
        return [{"type": "text", "text": "[screen check] " + f} for f in fb]

    def round_end(self) -> str | None:
        run = self.run
        if run is None:
            return None
        if run.status in ("refused",):
            return run.status
        return run.end_round()

    def cancelled_round_note(self, result: dict) -> str:
        """After a round stopped for a replan or a restarted reply: what already ran, and the screen now."""
        parts = []
        if result.get("diverged"):
            parts.append(f"Your reply was asked again and {result['diverged']}, so that round was stopped.")
        for f in (self.run.take_feedback() if self.run is not None else []):
            parts.append(f)
        ran = [(n, o) for n, o in (result.get("ran") or [])]
        if ran:
            parts.append("Already ran before the stop: " + "; ".join(
                f"{n}: {str(o).split(chr(10) + chr(10) + 'Now:', 1)[0][:200]}" for n, o in ran))
        try:
            view = self.private_view(self.fast.see()) or ""
        except Exception:
            view = ""
        if view:
            self.last_view = view
            parts.append("The screen now (ids work with act):\n" + view)
        return "[screen check] " + "\n".join(parts)

    def waits_for_yes(self) -> bool:
        """A step is waiting for the user's spoken yes: a reply asking for it is the task's next step, not a give-up."""
        ap = getattr(self, "approvals", None)
        return bool(ap is not None and getattr(ap, "pending", None))

    def done_check(self, spoken: str) -> str:
        """The model ended its reply. Returns "done", "continue" (feedback queued) or a failure status."""
        run = self.run
        if run is None or run.judged or not (run.acted or run.routine) or self.waits_for_yes():
            return "done"                      # nothing to check, or it was checked before it was said (push_on)
        most = int(run.cfg.get("max_rounds") or 0)
        left = most <= 0 or run.rounds < most
        if left and run.rounds_said_not_done >= 2:
            return "done"                      # the check and the model disagree twice in a row: no endless argument
        verdict, _ = run.check_done(spoken, left)
        run.rounds_said_not_done = run.rounds_said_not_done + 1 if verdict == "continue" else 0
        return verdict

    def quits_unacted(self, reply: str) -> bool:
        """The reply ended the request before anything was tried and gives up: True when the task goes on (verify.py)."""
        run = self.run
        return run is not None and not self.waits_for_yes() and run.quits_unacted(reply)

    def push_on(self, reply: str) -> bool:
        """The closing reply of a screen task, before it is said: True when the task goes on instead."""
        run = self.run
        if run is None or self.waits_for_yes():
            return False
        left = self.checklist_left()
        if left:
            run.feedback.append(left)
            return True
        return run.push_on(reply)

    def failure_text(self, status: str) -> str:
        run = self.run
        return verify_mod.failure_message(status, rounds=run.rounds if run else 0)

    def end_run(self, interrupted: bool = False, paused: bool = False):
        run, self.run = self.run, None
        self.road = self.model_override = None
        self.notes_shown = set()
        self._same_calls = {}
        try:
            self.capturer.stop()
        except Exception:
            pass
        if run is None:
            return
        if interrupted and run.status is None:
            run.status = "stopped"
        run.finish()
        if run.screen_t0 is not None and run.status not in ("done", "answered"):
            self.rec_failed = True                        # a recipe is kept only after a verified run
        if interrupted and run.screen_t0 is not None:
            self.stopped_at = time.time()          # the next action first takes a fresh look
        tid = getattr(run, "work_task", None)
        if tid:
            try:
                if paused:
                    self.worktasks.note_for(tid, "paused by the user")
                elif run.status in ("done", "answered"):
                    self.worktasks.done(tid, "done" + (f" (checked, p={run.verified_p:.2f})"
                                                       if run.verified_p is not None else ""))
                else:
                    self.worktasks.done(tid, f"not finished ({run.status})")
            except Exception:
                pass

    def _screen_tool_started(self):
        run = self.run
        if run is None:
            return
        first = run.screen_t0 is None
        run.screen_started()
        if first:
            self.disclose_once()
            try:
                if self.worktasks.active() is None and run.request:
                    run.work_task = self.worktasks.add(run.request, activate=True).id
            except Exception:
                pass

    # ------------------------------------------------------------------ act
    def _new_act(self):
        """A new act call, all its streamed batches together: its clicks are watched and counted from here."""
        f = self.fast
        self._view_before = self.last_view or ""
        f.changed_since = self.run.changed_since if self.run is not None else None
        f.stepped = self.run.note_done_dispatch if self.run is not None else None
        f.clicked_at, f.missed_click, f.clicks, f.acted_at = None, None, [0, 0], None

    def act_guarded(self, inp: dict, final: bool = True, guarded: bool = False) -> str:
        """run_act inside the screen-task checks: private mode, a fresh look after a stop, the stuck guard, the
        refusal limit, settle on a real screen change and changed-nothing feedback (verify.py)."""
        inp = actgrammar.with_then(dict(inp or {}))
        app = str(inp.get("app") or "")
        run = self.run
        if run is not None:
            self._screen_tool_started()
        why = self.private_why(app or self.front_app_name())
        if why:
            return "Not run: " + why
        if self.stopped_at and getattr(self, "last_view_t", 0.0) < self.stopped_at:
            got = None
            try:
                got = self.capturer.fresh(time.monotonic() - (time.time() - self.stopped_at),
                                          float(self._cfg("screen_tasks").get("fresh_after_stop_s") or 5.0))
            except Exception:
                pass
            self.stopped_at = None
            try:
                view = self.private_view(self.fast.see(app)) or ""
            except Exception:
                view = ""
            if view:
                self.last_view = view
            head = ("Not run: you were stopped since your last look at the screen, so these steps were planned on an "
                    "old view. Plan again from the screen as it is now.")
            if got is None and self.capturer.last_error:
                head += " (A fresh screenshot could not be taken; the text view below is fresh.)"
            return head + (f"\n\nNow:\n{view}" if view else "")
        steps = inp.get("steps") or []
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except ValueError:
                steps = None
        if isinstance(steps, list):
            for st in steps:
                if isinstance(st, dict) and st.get("do") == "type" and isinstance(st.get("text"), str):
                    st["text"] = redact.strip_invisible(st["text"])
            if run is not None and not guarded:
                keep = [st for st in steps if not run.repeats(st)]
                if steps and not keep:
                    return ("Skipped: you already ran exactly these actions twice without progress. Do something "
                            "different.")
                steps = keep
            inp["steps"] = steps
            if run is not None:
                steps = inp["steps"] = self.last_wait(steps, run)
                run.note_dispatch(steps)
                if any(isinstance(st, dict) and ("x" in st or st.get("do") == "click_xy") for st in steps):
                    run.visual = True
                hurry = getattr(self.capturer, "hurry", None)
                if hurry is not None:
                    hurry()
        if final:
            self._new_act()
        out = self.run_act(inp)
        if run is not None and getattr(self.fast, "missed_click", None):
            run.last_mutating = self.fast.missed_click         # the keys after it never went out: the click is judged
        if isinstance(out, str) and out.startswith("Stopped"):
            self.stopped_at = time.time()
        if run is not None and isinstance(out, str):
            run.refusal(out)
            if final:
                out = self.settle_act(out, app)
        return out

    @staticmethod
    def last_wait(steps: list, run) -> list:
        """Steps without a short wait at their end: instead of sleeping it out, the settle after the batch watches
        the screen for up to that long and goes on as soon as it is still."""
        st = steps[-1] if len(steps) > 1 else None
        if not (isinstance(st, dict) and st.get("do") == "wait"):
            return steps
        try:
            s = float(st["seconds"]) if st.get("seconds") is not None else float(st.get("ms") or 500) / 1000
        except (TypeError, ValueError):
            return steps
        if s > SHORT_WAIT_S:
            return steps                          # a real wait (a download, a timer)
        run.wait_s = max(run.wait_s, s)
        return steps[:-1]

    def with_picture(self, names: list[str], results: list) -> None:
        """After a round that acted by the picture: the screen as it is now goes back with the results, so the next
        move needs no look of its own. 19 Dec: a look after every click made each move of a game two requests."""
        run = self.run
        if run is None or not run.visual or "act" not in names or names[-1] == "look" \
                or not self._cfg("screen_tasks").get("picture_after_act", True):
            return
        try:
            shot = self.computer.screenshot()
            if shot == getattr(run, "last_shot", None):
                results.append({"type": "text", "text": "[screen now] Exactly the same picture as before."})
                return
            run.last_shot = shot
            d, (w, h) = self.computer.display, self.computer.size
            results.append({"type": "text", "text": f"[screen now] Monitor {d['index']} ({w}x{h} pixels), after your "
                            "steps. Click on it by position; no look needed."})
            results.append(computer_mod._image_block(shot))
        except Exception as e:
            self._srlog(f"  (no picture after the step: {type(e).__name__})")

    def settle_act(self, out: str, app: str) -> str:
        run = self.run
        if run is None or not isinstance(out, str):
            return out
        s = run.settle(view_t=time.monotonic())
        if not getattr(self.fast, "web_only", False):
            clicks, bad = getattr(self.fast, "clicks", (0, 0))
            clickstats.note(getattr(self.fast, "model_name", ""), clicks, int(s["missed_click"]), bad)
        head, sep, view = out.partition("\n\nNow:\n")
        if s["stale_view"] and sep:
            try:
                fresh = self.private_view(self.fast.see(app)) or view
                view = fresh
                self.last_view = fresh
            except Exception:
                pass
        if s["no_change"]:
            head = head + "\n" + s["no_change"]
        elif sep and (new := new_lines(getattr(self, "_view_before", ""), view)):
            head = f"{head}\nNew or changed since your last look (the rest was there before): {new}"
        return head + (sep + view if sep else "")

    def streamed_act(self):
        """A StreamedAct for an act call that is starting to stream, or None when streaming is off or unsafe."""
        run = self.run
        if run is None or not getattr(self, "turn_from_user", False):
            return None
        if not self._cfg("screen_tasks").get("stream_steps", True):
            return None
        nova = getattr(self, "nova", None)
        self._new_act()
        return streamguard.StreamedAct(
            run_batch=lambda steps, app, final: self.act_guarded({"steps": steps, "app": app}, final=False,
                                                                 guarded=True),
            hold=run.hold, skip=run.repeats,
            interrupted=lambda: bool(nova and nova.interrupt.is_set()), log=self._srlog)

    # ------------------------------------------------------------------ the streamed reply (_stream)
    def stream_attempt(self, result: dict) -> bool:
        """Before each try of a round's request (keys rotate on account errors). A retried reply's text and
        tools must agree with what already ran (Freefall stream_guard.py)."""
        g = result.get("guard")
        if g is None:
            result["guard"] = streamguard.StreamGuard()
            result["tool_outs"] = {}
            return True
        g.new_attempt()
        for sa in (result.get("acts") or {}).values():
            sa.close()
        result["acts"] = {}
        return g.diverged is None

    def guard_text(self, result: dict, piece: str) -> str:
        g = result.get("guard")
        if g is None:
            return piece
        out = g.feed(piece)
        if g.diverged is not None:
            result["diverged"] = g.diverged
        return out

    def start_streamed_act(self, index, result: dict):
        g = result.get("guard")
        if index is None or (g is not None and g.attempt > 0):
            return                                   # a retried reply never streams steps (they may have run)
        sa = self.streamed_act()
        if sa is not None:
            result.setdefault("acts", {})[index] = sa

    def feed_streamed_act(self, index, partial: str, result: dict):
        sa = (result.get("acts") or {}).get(index)
        if sa is not None and partial:
            try:
                sa.feed(partial)
            except Exception:
                sa.close()

    def early_tool(self, block, index, inp: dict, result: dict, cancel: threading.Event):
        """A tool call that closed while the reply still streams: run it now (guarded against retries)."""
        g = result.get("guard")
        outs = result.setdefault("tool_outs", {})
        if g is not None:
            verdict, k = g.tool(block.name, inp)
            if verdict == "skip" and k in outs:
                return outs[k]
            if verdict == "diverged":
                result["diverged"] = g.diverged
                cancel.set()
                return "Not run: the reply was asked again and planned different steps."
        else:
            k = len(outs)
        sa = (result.get("acts") or {}).pop(index, None) if index is not None else None
        if not hasattr(self, "worktasks"):        # a bare Brain (tests, benches): plain tools
            out = self.run_tool(block.name, inp) if sa is None else self.finish_streamed(sa, inp)
            outs[k] = out
            return out
        run = self.run
        if block.name in HOLD_TOOLS and run is not None and sa is None and not run.hold():
            result["early_done"] = True
            cancel.set()
            return "Not run: a check of the screen says the task is already complete."
        box = result.get("addressed")
        if box is not None:                          # heard without the name: act only once it is for Nova
            box["event"].wait(3.5)
            if box["p"] is not None and box["p"] < 0.5:
                if sa is not None:
                    sa.close()
                result["not_addressed"] = box["p"]
                cancel.set()
                return "Not run: this was not said to you."
        if sa is not None:
            out = self.after_screen_tool("act", inp, self.finish_streamed(sa, inp))
            if sa.stopped and run is not None and not run.hold():
                result["early_done"] = True
        else:
            out = self.run_tool(block.name, inp)
        outs[k] = out
        result.setdefault("ran", []).append((block.name, out))
        return out

    def close_streams(self, result: dict):
        for sa in (result.get("acts") or {}).values():
            sa.close()

    def finish_streamed(self, sa, inp: dict) -> str:
        out = sa.finish(inp if isinstance(inp, dict) else {})
        if sa.early_batches:
            self._srlog(f"  (ran {sa.early_batches} batch{'es' if sa.early_batches != 1 else ''} of steps while the "
                        "model was still writing)")
        return self.settle_act(out, str((inp or {}).get("app") or ""))

    # ------------------------------------------------------------------ tools
    REPEAT_TOOLS = {"see", "open_app", "browser", "open_url", "spotlight", "look", "tasks", "use_skill"}
    REPEAT_LIMIT = 2            # the same call (tool and input) runs at most this many times in one exchange

    def _repeat_call(self, name: str, inp: dict) -> str | None:
        """A model looping on one call (open_app Notes, see Notes, open_app Notes ...) gets told to move on
        instead of the call running a third time. act has its own stuck guard."""
        calls = getattr(self, "_same_calls", None)
        if calls is None:
            calls = self._same_calls = {}
        if name in ("act", "wait"):           # the screen moves on: looking at it again is a new look (the
            calls.clear()                     # third look of a whole game was refused, and every click after it)
        if name not in self.REPEAT_TOOLS:
            return None
        try:
            key = name + json.dumps(inp, sort_keys=True, default=str)
        except Exception:
            return None
        calls[key] = calls.get(key, 0) + 1
        if calls[key] <= self.REPEAT_LIMIT:
            return None
        return (f"Not run: you already called {name} with this same input {calls[key] - 1} times in this request and "
                "it did what it can. Do not call it again: go on to the next part of the task, or answer the user "
                "now with what you have.")

    def run_tool(self, name, inp):
        """Every tool call: the added tools, then the screen checks around the Brain's own tools."""
        inp = inp if isinstance(inp, dict) else {}
        if not hasattr(self, "worktasks"):
            return self._run_tool(name, inp)
        try:
            if name in LASTING_TOOLS and self.still_talking():
                why = self.until_they_stop()
                if why:
                    return why
            port = self.run_port_tool(name, inp)
            if port is not None:
                return port
            why = self.before_screen_tool(name, inp)
            if why:
                return "Not run: " + why
            again = self._repeat_call(name, inp)
            if again:
                return again
            if name in ("act", "open_app", "open_url", "browser"):
                self.moves = [*(getattr(self, "moves", None) or [])[:9], (name, dict(inp), self.last_view or "")]
                self.moved_at = time.time()
            out = self.act_guarded(inp) if name == "act" else self._run_tool(name, inp)
            if name in ("look", "inspect") and self.run is not None:
                self.run.visual = True        # from now each act brings its picture back (with_picture)
        except Exception as e:
            return f"Error: {redact.error_text(e)}"
        self._note_for_check(name, inp, out)
        if name == "use_skill" and isinstance(out, str) and out.startswith("---"):
            out += ("\n\nDo every step of this skill now, each with its own tool call, in order (a page in Chrome: "
                    "browser open with its address), then answer. Say only what you actually did.")
        if isinstance(out, str):
            if out.startswith("Error: "):
                out = "Error: " + redact.redact_provider_text(out[7:])
            if name == "recent_activity":
                out = redact.fence("What was on screen lately", out, cap=6000,
                                   note="page titles and addresses come from apps and web pages.")
            elif name == "recall":
                out = redact.fence("Earlier conversations", out, cap=12000,
                                   note="they are records of past talk; the current request wins.")
        return self.after_screen_tool(name, inp, out)

    def _note_for_check(self, name: str, inp: dict, out):
        """Opens and saved routines, for the done check (opening is not a screen step, so it was invisible)."""
        run = self.run
        if run is None or not isinstance(out, str) or out.startswith(("Error", "Not run", "Could not", "Refused")):
            return
        try:
            if name == "open_app":
                run.note_open(f"app {inp.get('name')}")
            elif name == "open_url" or (name == "browser" and inp.get("action") == "open"):
                run.note_open(f"page {inp.get('url') or inp.get('query')}")
            elif name == "use_skill":
                body = out.split("\n---\n", 1)[-1] if out.startswith("---") else out
                run.note_routine(" ".join(body.split()))
        except Exception:
            pass

    def run_port_tool(self, name: str, inp: dict):
        """The tools this module adds; None for any other tool."""
        if name == "work_task":
            out = self.worktasks.run_tool(inp)
            if (inp or {}).get("action") == "done" and self.run is not None and "is done" in str(out):
                self.run.note_progress()
            if (inp or {}).get("action") == "plan" and self.run is not None:
                self.run.checklist = True
            return out
        if name == "app_notes":
            return app_notes_mod.run_tool(self.app_notes, inp)
        if name == "privacy":
            s = self.settings.get()
            if (inp or {}).get("action") == "status":
                c, p = s.get("capture") or {}, s.get("privacy") or {}
                return (f"Private mode: {c.get('private_app') or 'off'}. Hidden apps: "
                        f"{', '.join(c.get('hidden_apps') or []) or 'none'}. Nova's own windows in captures: "
                        f"{'shown' if c.get('own_windows') else 'hidden'}. Run logs: "
                        f"{'on' if p.get('run_logs') else 'off'}. Monitor: {c.get('display') or 'front'}.")
            return disclosure_mod.text(getattr(self.keys, "client", None), s)
        return None

    def worked_in(self, app: str) -> bool:
        """Did Nova just open this app or act in it, for the user's request?"""
        if time.time() - getattr(self, "moved_at", 0.0) > JUST_MOVED_S:
            return False
        used = {view_app(self.last_view or ""), *(str(inp.get(k) or "") for _n, inp, _v in self.moves for k in ("name", "app"))}
        return app.lower() in {u.lower() for u in used if u}

    def before_screen_tool(self, name: str, inp: dict) -> str | None:
        """Checks before a screen tool runs: None to go on, or the reason it must not."""
        if name not in SCREEN_TOOLS:
            return None
        self._screen_tool_started()
        if name in ("see",):
            return self.private_why(str((inp or {}).get("app") or "") or self.front_app_name())
        if name in ("hover", "inspect", "copy_region", "point", "take_screenshot"):     # they read or act on the front app's screen
            return self.private_why(str((inp or {}).get("app") or "") or self.front_app_name())
        if name == "open_app":
            return self.private_why(str((inp or {}).get("name") or ""))
        return None

    def shortcuts(self, app: str) -> str:
        """The keyboard shortcuts this app itself lists in its menus, once per app in a conversation, or "". Read live, so it
        is right for any app, its version and its language, and for shortcuts the user changed."""
        key = (getattr(self, "session_id", None), app.lower())
        if not app or key in self._shortcuts_told:
            return ""
        self._shortcuts_told.add(key)
        try:
            front = apps.front_app()
            pid = front.get("pid") if front.get("name") == app else apps.app_pid(app)
            got = [f"{c['path'][-1]} {c['keys']}" for c in axmenu.menu_commands(pid) if c["keys"]] if pid else []
        except Exception:
            return ""
        return f"{app}'s own shortcuts (a key step in act, alone or between clicks): " + "; ".join(got) if got else ""

    def after_screen_tool(self, name: str, inp: dict, out):
        """App notes for the app in use (once per app per exchange) after a screen tool's result."""
        if name not in ("see", "act", "open_app", "browser", "open_url") or not isinstance(out, str):
            return out
        view = out.split("\n\nNow:\n", 1)[-1] if name == "act" else out
        app = view_app(view) or str((inp or {}).get("app") or (inp or {}).get("name") or "")
        keys = self.shortcuts(app)
        out = out + "\n\n" + keys if keys else out
        if not self._cfg("privacy").get("app_notes", True):
            return out
        tip = app_tips.tip_for(app) if app and "tip:" + app.lower() not in self.notes_shown else None
        if tip:
            self.notes_shown.add("tip:" + app.lower())
            out = out + "\n\n" + tip
        site = app_tips.site_tip_for(out) or app_tips.site_tip_for(str((inp or {}).get("url") or ""))
        if site and "site:" + site[0] not in self.notes_shown:
            self.notes_shown.add("site:" + site[0])
            out = out + "\n\n" + site[1]
        if not app or app.lower() in self.notes_shown:
            return out
        got = self.app_notes.for_app(app)
        if not got:
            return out
        self.notes_shown.add(app.lower())
        return out + "\n\n" + app_notes_mod.prompt_block(got)

    def context_lines(self, front_app: str = "") -> list[str]:
        """Lines for the context of each request: working tasks and notes, app notes for the front app."""
        out = []
        try:
            w = self.worktasks.context()
            if w:
                out.append(w)
        except Exception:
            pass
        keys = self.shortcuts(front_app) if front_app and not self.private_why(front_app) else ""
        if keys:
            out.append(keys)
        if front_app and self._cfg("privacy").get("app_notes", True) and not self.private_why(front_app):
            # The front app's know-how (its skill) with the request itself: the model often acts on its first
            # move, before any tool result could carry it (cmd+a in Keynote's outline, twice).
            key = "tip:" + front_app.lower()
            if key not in self.notes_shown:
                tip = app_tips.tip_for(front_app)
                if tip:
                    self.notes_shown.add(key)
                    out.append(tip)
            got = self.app_notes.for_app(front_app)
            if got:
                self.notes_shown.add(front_app.lower())
                out.append(app_notes_mod.prompt_block(got))
        c = self._cfg("capture")
        if c.get("private_app"):
            out.append(f"Private mode is on: you may only read and act in {c['private_app']}.")
        return out


def own_windows_on() -> bool:
    """capture.own_windows: Nova's own overlay windows are visible to captures (read at start; a restart
    applies a change)."""
    try:
        return bool((settings.Settings().get().get("capture") or {}).get("own_windows"))
    except Exception:
        return False


# ---------------------------------------------------------------------- the exchange loop (Nova._converse)
def say_end(nova, text: str):
    """Speak a closing line, and keep it in the thread and the conversation."""
    if not text:
        return
    nova._say(text)
    nova.brain.archive("nova", text)
    nova.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": text}]})


def round_cut(nova, result: dict, spoken: str, thread=None):
    """A round the screen checks stopped before it finished. Returns "continue" to run another round, or the
    value _converse returns."""
    brain = nova.brain
    brain.close_streams(result)
    if thread is not None:
        thread.join(timeout=30)                 # a tool already running finishes before the next round
    if result.get("not_addressed") is not None:
        brain.history.append({"role": "assistant", "content": [{"type": "text", "text": "[silent]"}]})
        nova_log(brain, f"  (not for me, p={result['not_addressed']:.2f}; stayed quiet)")
        return "silent"
    if result.get("early_done"):
        run = brain.run
        if run is not None:
            run.early_done()
            if run.status is None:
                run.status = "done"
        say_end(nova, "Done.")
        return None
    brain.archive("nova", spoken) if spoken else None
    brain.history.append({"role": "assistant", "content": [{"type": "text", "text": spoken or
                                                            "(stopped to look at the screen again)"}]})
    brain.history.append({"role": "user", "content": [{"type": "text", "text": brain.cancelled_round_note(result)}]})
    return "continue"


def needs_cut(result: dict) -> bool:
    return bool(result.get("early_done") or result.get("replan") or result.get("diverged")
                or result.get("not_addressed") is not None)


def nova_log(brain, msg: str):
    try:
        brain._srlog(msg)
    except Exception:
        pass
