"""Task history: every request Nova handled, each action with its six clocks, a live step list for the
menu bar, and replay (the record with its timing table, or the request again as a dry run).

Ported from Freefall: src/freefall/clock.py (ActionTiming and the six clocks), brain/loop.py timing_table,
cli.py replay, app HistoryView.swift (tasks by day, clock bars) and AppState TaskBook (newest 200 kept).

The six clocks for one action (milliseconds), as Nova measures them:
  observation   newest view or screenshot captured -> model request sent (age of what the model sees)
  transport     request sent -> response headers received
  inference     response headers -> start of this tool call in the model's reply
  dispatch      tool call complete -> its input posted (the safety gate and the steps; for act, until the
                last step was sent and Nova starts waiting for the app)
  app_response  input posted -> the app settled (page load or a short settle)
  feedback      app settled -> the next model request that includes the result
`line` (tool call start -> complete: how long the model took to write it) and `total` (observation start ->
posted) are recorded too, like Freefall. Observation is split three ways, to see where it goes: `view_tools` (view
read -> the last tool of that round done: checks after the view and other tools), `view_reply` (view read -> the
model's reply that started it fully written) and `round_prep` (last tool done -> next request sent).

Nothing here posts input. Nova installs it with one call, instrument(nova), which wraps a few methods on the
running instances (archive, converse, the model stream, run_tool, settle and the view readers).

Files: DATA/history/tasks.jsonl (one finished task per line, newest last, at most `history.keep_tasks`).
Typed text is not stored unless `history.keep_typed_text` is on: a step that typed shows only its length.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from novakit.core import paths

CLOCKS = ("observation", "transport", "inference", "dispatch", "app_response", "feedback")
CLOCK_NAMES = {"observation": "See", "transport": "Send", "inference": "Think", "dispatch": "Act",
               "app_response": "App", "feedback": "Check"}
KEEP_TASKS = 200            # Freefall keeps the newest 200 finished records
MAX_STEPS = 400             # per task, so one runaway task cannot grow without end
READ_ONLY_TOOLS = {"see", "look", "inspect", "spotlight", "recent_activity", "check_email", "read_email", "calendar"}
DRY_RUN_NOTE = ("[Dry run from History: plan this request and say in a few words what you would do, step by step. "
                "Nothing will be clicked, typed, opened or sent: tools that change anything are blocked in a dry run "
                "and only report what they would have done. Read-only tools like see still work.]")


def data_dir() -> Path:
    return paths.data_dir()


def ms(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round((b - a) * 1000.0, 1)


@dataclass
class ActionTiming:
    """Monotonic marks (seconds, time.perf_counter) for one action. Derived ms via clocks()."""
    turn: int
    index: int
    command: str
    frame_t: float | None = None
    request_t: float | None = None
    headers_t: float | None = None
    line_start_t: float | None = None
    line_done_t: float | None = None
    dispatched_t: float | None = None
    app_response_t: float | None = None
    feedback_t: float | None = None
    tools_done_t: float | None = None       # the round before this request: its last tool finished
    reply_done_t: float | None = None       # the round before this request: the model's reply fully written
    waited_ms: float | None = None          # time spent waiting for the user (an approval)
    extra: dict = field(default_factory=dict)

    def clocks(self) -> dict[str, float | None]:
        headers = self.headers_t if self.headers_t is not None else self.request_t
        return {
            "observation": ms(self.frame_t, self.request_t),
            "transport": ms(self.request_t, self.headers_t),
            "inference": ms(headers, self.line_start_t),
            "dispatch": ms(self.line_done_t, self.dispatched_t),
            "app_response": ms(self.dispatched_t, self.app_response_t),
            "feedback": ms(self.app_response_t, self.feedback_t),
            "line": ms(self.line_start_t, self.line_done_t),
            "view_tools": ms(self.frame_t, self.tools_done_t),
            "view_reply": ms(self.frame_t, self.reply_done_t),
            "round_prep": ms(self.tools_done_t, self.request_t),
            "total": ms(self.frame_t if self.frame_t is not None else self.request_t,
                        self.app_response_t if self.app_response_t is not None else self.dispatched_t),
        }


def timing_table(rows: list[dict]) -> str:
    """Freefall's timing table. rows: dicts with turn, index, command and a clocks dict."""
    cols = ["observation", "transport", "inference", "line", "dispatch", "app_response", "feedback", "total"]
    short = ["obs", "net", "inf", "line", "disp", "app", "fb", "total"]
    head = f"{'#':>5}  {'command':<34}" + "".join(f"{s:>7}" for s in short)
    out = [head, "-" * len(head)]
    for t in rows:
        c = t.get("clocks") or {}
        cells = "".join(f"{'-' if c.get(k) is None else format(c[k], '.0f'):>7}" for k in cols)
        cmd = str(t.get("command") or "")
        cmd = cmd if len(cmd) <= 34 else cmd[:31] + "..."
        out.append(f"{t.get('turn', 0)}.{t.get('index', 0):<3}  {cmd:<34}{cells}")
    return "\n".join(out)


# ------------------------------------------------------------------ describing steps in plain words
def _clip(s, n=40) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "..."


def describe_step(step: dict, keep_text: bool = False) -> str:
    """One act step in plain words, e.g. 'Click e12', 'Type 14 characters into e5', 'Press cmd+s'."""
    if not isinstance(step, dict):
        return "Unknown step"
    do = str(step.get("do") or step.get("action") or "").lower()
    target = str(step.get("id") or "")
    on = f" {target}" if target else ""
    text = step.get("text")
    if do in ("click", "press"):
        return f"Click{on}" if target else "Click"
    if do in ("double_click", "right_click", "triple_click", "middle_click", "hover"):
        return do.replace("_", " ").capitalize() + on
    if do == "click_xy":
        return f"Click at {step.get('x')},{step.get('y')}"
    if do in TYPING_STEPS:
        what = f'"{_clip(text, 30)}"' if keep_text else f"{len(str(text or ''))} characters"
        return f"Type {what}" + (f" into {target}" if target else "")
    if do in ("key", "keys", "hotkey"):
        return f"Press {_clip(step.get('keys') or step.get('key') or text, 24)}"
    if do == "scroll":
        return f"Scroll {step.get('direction') or step.get('dir') or ''}{on}".strip()
    if do == "drag":
        return f"Drag{on}" + (f" to {step.get('to')}" if step.get("to") else "")
    if do == "wait":
        return f"Wait {step.get('seconds') or 0.5} s"
    if do in ("open", "open_app"):
        return f"Open {_clip(step.get('app') or text or target, 30)}"
    return (do or "step").replace("_", " ").capitalize() + on


TYPING_STEPS = ("type", "insert", "set", "fill", "write")


def redact_input(name: str, inp: dict, keep_text: bool) -> dict:
    """What is stored for a tool call: typed text only as its length unless kept on purpose."""
    try:
        out = json.loads(json.dumps(inp, default=str))
    except (TypeError, ValueError):
        return {}
    if keep_text or not isinstance(out, dict):
        return out if isinstance(out, dict) else {}
    steps = out.get("steps")
    if isinstance(steps, list):
        for st in steps:
            if isinstance(st, dict) and isinstance(st.get("text"), str) and \
                    str(st.get("do") or "").lower() in TYPING_STEPS:
                st["text"] = f"[{len(st['text'])} characters]"
    if name != "see":
        for k in ("body", "text", "content"):
            if isinstance(out.get(k), str) and out[k]:
                out[k] = f"[{len(out[k])} characters]"
    return out


def describe_tool(name: str, inp: dict, keep_text: bool = False) -> list[str]:
    """Rows for the live step list: one per act step, else one for the tool."""
    inp = inp if isinstance(inp, dict) else {}
    if name == "act":
        steps = inp.get("steps") or []
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except ValueError:
                steps = []
        rows = [describe_step(s, keep_text) for s in steps if isinstance(s, dict)]
        return rows or ["Act"]
    if name == "see":
        app = inp.get("app") or "the front app"
        return [f"Find \"{_clip(inp['find'], 24)}\" in {app}" if inp.get("find") else f"Read {app}"]
    if name == "look":
        return ["Look at the screen"]
    if name == "open_app":
        return [f"Open {_clip(inp.get('app') or inp.get('name'), 30)}"]
    if name == "open_url":
        return [f"Open {_clip(inp.get('url'), 34)}"]
    if name == "guide":
        return ["Show you how"]
    if name == "hover":
        return [f"Hover over {inp['id']}" if inp.get("id") else f"Hover at {_xy(inp)}"]
    if name == "inspect":
        return [f"Zoom in at {_xy(inp)}"]
    if name == "copy_region":
        return [f"Copy a picture of the screen at {_xy(inp)}"]
    if name == "point":
        return [f"Point: {_clip(inp.get('instruction'), 30)}"]
    return [name.replace("_", " ").capitalize()]


def _xy(inp: dict) -> str:
    try:
        return f"{int(float(inp['x']))}, {int(float(inp['y']))}"
    except (KeyError, TypeError, ValueError):
        return "a spot"



def outcome_of(output) -> str:
    """done, failed or waiting, from a tool's result text."""
    if not isinstance(output, str):
        return "done"
    head = output.split("Now:")[0]
    low = head.lower()
    if low.startswith("needs a spoken yes") or "needs approval" in low:
        return "waiting"
    if low.startswith(("stopped", "refused", "error", "dry run: not done")) or "check failed" in low or \
            "could not" in low or "is not running" in low or "unknown step" in low:
        return "failed"
    return "done"


# ----------------------------------------------------------------------------------- the history
class History:
    """Live task plus the saved history. Thread safe."""

    def __init__(self, path: str | Path | None = None, settings=None, clock=time.perf_counter, wall=time.time):
        self.path = Path(path) if path else data_dir() / "history" / "tasks.jsonl"
        self.settings = settings
        self.clock, self.wall = clock, wall
        self._lock = threading.RLock()
        self.current: dict | None = None
        self._timings: list[ActionTiming] = []
        self._turn = 0
        self._last_frame_t: float | None = None
        self._tools_done_t: float | None = None
        self._reply_done_t: float | None = None
        self._await_feedback: list[ActionTiming] = []
        self._local = threading.local()
        self.typed: list[tuple[str, bool]] = []
        self.dry_now = False

    # -- policy ---------------------------------------------------------------------------------
    def _pref(self, key, default):
        try:
            h = (self.settings.get() if self.settings is not None else {}).get("history") or {}
            v = h.get(key, default)
            return default if v is None else v
        except Exception:
            return default

    @property
    def enabled(self) -> bool:
        return bool(self._pref("enabled", True))

    @property
    def keep_text(self) -> bool:
        return bool(self._pref("keep_typed_text", False))

    # -- task lifecycle -------------------------------------------------------------------------
    def begin(self, title: str, source: str = "voice", dry_run: bool = False) -> dict:
        with self._lock:
            if self.current is not None:
                self.end("stopped", "Replaced by a new request.")
            self.current = {"id": uuid.uuid4().hex[:12], "title": _clip(title, 160) or "Request", "source": source,
                            "mode": "dry run" if dry_run else "live", "started": self.wall(), "ended": None,
                            "t0": self.clock(), "state": "active", "steps": [], "notes": []}
            self._timings = []
            self._turn = 0
            return self.current

    def end(self, outcome: str = "done", note: str = "") -> dict | None:
        """outcome: done | failed | stopped. Returns the saved record (None when nothing was active)."""
        with self._lock:
            t = self.current
            if t is None:
                return None
            self.current = None
            t["ended"] = self.wall()
            t["duration"] = round(self.clock() - t.pop("t0"), 3)
            if any(s["status"] == "active" for s in t["steps"]):
                for s in t["steps"]:
                    if s["status"] in ("active", "todo"):
                        s["status"] = "stopped" if outcome == "stopped" else "failed"
            if outcome == "done" and any(s["status"] == "failed" for s in t["steps"]):
                outcome = "failed"
            t["state"] = outcome
            if note:
                t["notes"].append(note)
            t["actions"] = [self._timing_row(a) for a in self._timings]
            self._timings = []
            if self.enabled:
                self._append(t)
            return t

    def discard(self):
        """The request was not for Nova (or the user was only pausing): keep nothing."""
        with self._lock:
            self.current = None
            self._timings = []
            self._await_feedback = []

    def _timing_row(self, a: ActionTiming) -> dict:
        return {"turn": a.turn, "index": a.index, "command": a.command, "clocks": a.clocks(),
                "waited_ms": a.waited_ms, "ok": a.extra.get("ok", True), "text": a.extra.get("text", "")}

    # -- clocks -------------------------------------------------------------------------------------
    def mark_frame(self):
        self._last_frame_t = self.clock()

    def request_started(self) -> dict:
        """A model request is going out on this thread. Returns the per-request record."""
        now = self.clock()
        with self._lock:
            for a in self._await_feedback:
                a.feedback_t = now
            self._await_feedback = []
            self._turn += 1
            rec = {"turn": self._turn, "request_t": now, "frame_t": self._last_frame_t, "headers_t": None,
                   "tools_done_t": self._tools_done_t, "reply_done_t": self._reply_done_t, "blocks": {}, "order": []}
        self._local.rec = rec
        return rec

    def request_finished(self):
        self._local.rec = None
        self._reply_done_t = self.clock()

    def stream_headers(self):
        rec = getattr(self._local, "rec", None)
        if rec is not None and rec["headers_t"] is None:
            rec["headers_t"] = self.clock()

    def tool_block_start(self, block_id: str, name: str):
        rec = getattr(self._local, "rec", None)
        if rec is None:
            return
        rec["blocks"][block_id] = {"name": name, "start": self.clock(), "stop": None}
        rec["order"].append(block_id)

    def tool_block_stop(self, block_id: str):
        rec = getattr(self._local, "rec", None)
        if rec is not None and block_id in rec["blocks"]:
            rec["blocks"][block_id]["stop"] = self.clock()
            with self._lock:
                self._last_rec = rec

    def _claim_block(self, name: str):
        """The newest finished tool call of this name not yet matched to a run (any thread)."""
        rec = getattr(self._local, "rec", None) or getattr(self, "_last_rec", None)
        if rec is None:
            return None, None
        for bid in rec["order"]:
            b = rec["blocks"][bid]
            if b["name"] == name and not b.get("claimed"):
                b["claimed"] = True
                return rec, b
        return rec, None

    # -- tool runs ----------------------------------------------------------------------------------
    def tool_started(self, name: str, inp: dict) -> dict:
        """A tool is about to run. Adds its rows to the live step list. Returns a token for tool_finished."""
        rows = describe_tool(name, inp, self.keep_text)
        with self._lock:
            rec, block = self._claim_block(name)
            idx = len(self._timings) + 1
            a = ActionTiming(turn=rec["turn"] if rec else self._turn, index=idx,
                             command=f"{name} {json.dumps(redact_input(name, inp, self.keep_text))[:120]}")
            if rec:
                a.frame_t, a.request_t, a.headers_t = rec["frame_t"], rec["request_t"], rec["headers_t"]
                a.tools_done_t, a.reply_done_t = rec.get("tools_done_t"), rec.get("reply_done_t")
            if block:
                a.line_start_t, a.line_done_t = block["start"], block["stop"]
            else:
                a.line_done_t = self.clock()
            a.extra["text"] = "; ".join(rows)
            if len(self._timings) < MAX_STEPS:
                self._timings.append(a)
            first = None
            t = self.current
            if t is not None and len(t["steps"]) < MAX_STEPS:
                first = len(t["steps"])
                for r in rows:
                    t["steps"].append({"text": r, "tool": name, "status": "active", "ms": 0.0,
                                       "t": self.clock()})
            self._local.posted = None
            return {"timing": a, "first": first, "n": len(rows), "t": self.clock()}

    def mark_posted(self):
        """The last input of the running act was sent; Nova now waits for the app to settle."""
        self._local.posted = self.clock()

    def mark_settled(self):
        self._local.settled = self.clock()

    def tool_finished(self, token: dict, output) -> str:
        status = outcome_of(output)
        now = self.clock()
        posted = getattr(self._local, "posted", None)
        settled = getattr(self._local, "settled", None)
        self._local.posted = self._local.settled = None
        with self._lock:
            self._tools_done_t = now
            a: ActionTiming = token["timing"]
            a.dispatched_t = posted if posted is not None and posted >= token["t"] else now
            a.app_response_t = settled if settled is not None and settled >= a.dispatched_t else now
            a.extra["ok"] = status != "failed"
            if status == "waiting":
                a.extra["waiting_since"] = now
            self._await_feedback.append(a)
            t = self.current
            if t is not None and token["first"] is not None:
                for s in t["steps"][token["first"]: token["first"] + token["n"]]:
                    s["status"] = status
                    s["ms"] = round((now - s.pop("t", now)) * 1000, 1)
            return status

    # -- live view for the menu bar ------------------------------------------------------------------
    def live(self) -> dict | None:
        with self._lock:
            t = self.current
            if t is None:
                return None
            now = self.clock()
            steps = []
            for s in t["steps"][-30:]:
                d = {k: v for k, v in s.items() if k != "t"}
                if s["status"] == "active" and "t" in s:
                    d["ms"] = round((now - s["t"]) * 1000, 1)
                steps.append(d)
            return {"id": t["id"], "title": t["title"], "source": t["source"], "mode": t["mode"],
                    "started": t["started"], "elapsed": round(now - t["t0"], 2), "steps": steps,
                    "waiting": any(s["status"] == "waiting" for s in t["steps"])}

    # -- typed requests and dry runs ---------------------------------------------------------------------
    def expect_typed(self, text: str, dry_run: bool = False):
        """The command box sent this text; the next request with the same words is marked typed (or dry run)."""
        key = " ".join((text or "").split()).lower()
        with self._lock:
            self.typed = [p for p in self.typed if p[0] != key][-4:] + [(key, bool(dry_run))]

    def take_typed(self, text: str) -> dict | None:
        key = " ".join((text or "").split()).lower()
        with self._lock:
            for i, (k, dry) in enumerate(self.typed):
                if key and (k == key or key.endswith(k) or k.endswith(key)):
                    del self.typed[i]
                    return {"dry_run": dry}
        return None

    # -- storage --------------------------------------------------------------------------------------
    def _append(self, rec: dict):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            keep = int(self._pref("keep_tasks", KEEP_TASKS) or KEEP_TASKS)
            if self.path.stat().st_size > 256 * 1024 or len(self._read_lines()) > keep:
                self._trim(keep)
        except OSError:
            pass

    def _read_lines(self) -> list[str]:
        try:
            return self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

    def _trim(self, keep: int):
        lines = [ln for ln in self._read_lines() if ln.strip()][-keep:]
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
        os.replace(tmp, self.path)

    def tasks(self, limit: int = KEEP_TASKS, query: str = "") -> list[dict]:
        """Newest first. A cut-off last line (a crash mid-write) is skipped."""
        out = []
        q = query.strip().lower()
        for ln in reversed(self._read_lines()):
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            if q and q not in str(rec.get("title", "")).lower():
                continue
            out.append(rec)
            if len(out) >= limit:
                break
        return out

    def get(self, task_id: str) -> dict | None:
        return next((t for t in self.tasks() if t.get("id") == task_id), None)

    def recent(self, limit: int = 5) -> list[dict]:
        return [{"id": t["id"], "title": t.get("title"), "state": t.get("state"), "started": t.get("started"),
                 "duration": t.get("duration"), "mode": t.get("mode")} for t in self.tasks(limit)]


def replay_text(rec: dict) -> str:
    """Freefall's `replay`: a recorded task with its notes and timing table."""
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(rec.get("started") or 0))
    lines = [f"replay {rec.get('id')}: {rec.get('title')}",
             f"{when}, {rec.get('mode', 'live')}, {rec.get('source', 'voice')}, {rec.get('state')}, "
             f"{rec.get('duration', 0):.1f} s"]
    for s in rec.get("steps") or []:
        lines.append(f"  [{s.get('status', '?'):<7}] {s.get('text')}  {(s.get('ms') or 0) / 1000:.2f} s")
    for n in rec.get("notes") or []:
        lines.append(f"  note: {n}")
    if rec.get("actions"):
        lines.append("")
        lines.append(timing_table(rec["actions"]))
    return "\n".join(lines)


# ---------------------------------------------------------------------- wiring into the running Nova
class _StreamProxy:
    """Wraps the model's event stream to time headers and each tool call. Everything else passes through."""

    def __init__(self, inner, hist: History):
        self._inner, self._hist = inner, hist

    def __iter__(self):
        h = self._hist
        for ev in self._inner:
            try:
                typ = getattr(ev, "type", "")
                cb = getattr(ev, "content_block", None)
                if typ == "content_block_start" and cb is not None and getattr(cb, "type", "") == "tool_use":
                    h.tool_block_start(cb.id, cb.name)
                elif typ == "content_block_stop" and cb is not None and getattr(cb, "type", "") == "tool_use":
                    h.tool_block_stop(cb.id)
            except Exception:
                pass
            yield ev

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _StreamManagerProxy:
    def __init__(self, inner, hist: History):
        self._inner, self._hist = inner, hist

    def __enter__(self):
        s = self._inner.__enter__()          # the request is made here; it returns once headers arrive
        self._hist.stream_headers()
        return _StreamProxy(s, self._hist)

    def __exit__(self, *exc):
        return self._inner.__exit__(*exc)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _Passthrough:
    def __init__(self, inner, hist: History, path: tuple):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_hist", hist)
        object.__setattr__(self, "_path", path)

    def __getattr__(self, name):
        val = getattr(self._inner, name)
        path = self._path + (name,)
        if path in (("beta",), ("beta", "messages"), ("messages",)):
            return _Passthrough(val, self._hist, path)
        if name == "stream" and path[-2:] == ("messages", "stream"):
            hist = self._hist
            return lambda *a, **kw: _StreamManagerProxy(val(*a, **kw), hist)
        return val


def instrument(nova, hist: History | None = None) -> History:
    """Install history on a running Nova (instance wrappers only; nothing changes when it fails)."""
    brain = nova.brain
    hist = hist or History(settings=getattr(brain, "settings", None))
    state = {"user_text": "", "source": "voice"}

    orig_archive = brain.archive

    def archive(role, text, meta=None):
        if role == "user":
            state["user_text"] = text
        return orig_archive(role, text, meta) if meta is not None else orig_archive(role, text)
    brain.archive = archive

    orig_converse = nova.converse

    def converse(user_content, t_heard=None):
        title = state["user_text"] or _first_text(user_content)
        typed = hist.take_typed(title)
        source = "typed" if typed else "voice"
        dry = bool(typed and typed["dry_run"])
        if dry and isinstance(user_content, list):
            user_content = list(user_content) + [{"type": "text", "text": DRY_RUN_NOTE}]
        hist.begin(title, source, dry_run=dry)
        hist.dry_now = dry
        r = "error"
        try:
            r = orig_converse(user_content, t_heard)
            return r
        finally:
            hist.dry_now = False
            state["user_text"] = ""
            if r in ("silent", "continued"):
                hist.discard()
            else:
                hist.end({"interrupted": "stopped", "error": "failed"}.get(r, "done"))
    nova.converse = converse

    orig_stream = brain._stream

    def stream(out, result, cancel):
        hist.request_started()
        try:
            return orig_stream(out, result, cancel)
        finally:
            hist.request_finished()
    brain._stream = stream

    orig_run_tool = brain.run_tool

    def run_tool(name, inp):
        tok = hist.tool_started(name, inp if isinstance(inp, dict) else {})
        if getattr(hist, "dry_now", False) and not _read_only(name, inp):
            out = f"Dry run: not done. Would run {name} with {json.dumps(inp, default=str)[:300]}."
        else:
            out = orig_run_tool(name, inp)
        hist.tool_finished(tok, out)
        return out
    brain.run_tool = run_tool

    fast = getattr(brain, "fast", None)
    if fast is not None:
        orig_settle = fast.settle

        def settle(*a, **kw):
            hist.mark_posted()
            try:
                return orig_settle(*a, **kw)
            finally:
                hist.mark_settled()
        fast.settle = settle
        orig_see = fast.see

        def see(*a, **kw):
            out = orig_see(*a, **kw)
            hist.mark_frame()
            return out
        fast.see = see

    for owner, name in ((nova, "_front_view"), (brain, "screen")):
        orig = getattr(owner, name, None)
        if callable(orig):
            def wrapped(*a, _orig=orig, **kw):
                out = _orig(*a, **kw)
                hist.mark_frame()
                return out
            setattr(owner, name, wrapped)

    keys = getattr(brain, "keys", None)
    if keys is not None and isinstance(getattr(keys, "entries", None), list):
        keys.entries = [(n, c if isinstance(c, _Passthrough) else _Passthrough(c, hist, ()))
                        for n, c in keys.entries]
    return hist


def _read_only(name, inp) -> bool:
    if name in READ_ONLY_TOOLS:
        return True
    inp = inp if isinstance(inp, dict) else {}
    if name == "tasks" and str(inp.get("action") or "list") == "list":
        return True
    if name == "schedule" and str(inp.get("action") or "list") == "list":
        return True
    if name == "browser" and str(inp.get("action") or "") in ("list", "tabs"):
        return True
    return False


def _first_text(content) -> str:
    if isinstance(content, str):
        return content
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            return b.get("text", "")
    return ""


# ------------------------------------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="nova history", description="Nova's task history and timing.")
    sub = ap.add_subparsers(dest="cmd")
    ls = sub.add_parser("list", help="the newest tasks")
    ls.add_argument("-n", type=int, default=20)
    ls.add_argument("--search", default="")
    rp = sub.add_parser("replay", help="print a recorded task with its timing table (default: the newest)")
    rp.add_argument("id", nargs="?")
    args = ap.parse_args(argv)
    h = History()
    if args.cmd in (None, "list"):
        rows = h.tasks(getattr(args, "n", 20), getattr(args, "search", ""))
        if not rows:
            print("No tasks yet.")
        for t in rows:
            when = time.strftime("%a %H:%M", time.localtime(t.get("started") or 0))
            print(f"{t['id']}  {when}  {t.get('state', ''):<8} {t.get('duration', 0):6.1f} s  {t.get('title')}")
        return 0
    rec = h.get(args.id) if args.id else next(iter(h.tasks(1)), None)
    if rec is None:
        print("No such task." if args.id else "No tasks yet.", file=sys.stderr)
        return 1
    print(replay_text(rec))
    return 0


if __name__ == "__main__":
    sys.exit(main())
