"""Recorded turns, replayed: the same model replies give the same history, tool calls and spoken lines.

A safety net for moving the turn code around (the turn pipeline, tool trust, the speak gate). Each case feeds a real
Brain and a real Nova a fixed list of model replies through a fake client, with fake hands and no voice, and compares
what the turn did with the record in tests/fixtures/turns/<case>.json. NOVA_RECORD_TURNS=1 writes the records again
(only when a change of behaviour is meant; the diff of the record shows it).
"""
import json
import os
import threading
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace as ns

import pytest

from novakit.hands import act_result
from novakit.hands import axmenu
from novakit.app import runtime as nova_runtime
from novakit.core.types import Origin, Turn
from novakit.brain import brain as nova_brain
from novakit.core import paths
from novakit.hands import capture, screen_run, screen_run_view
from novakit.ui import overlay_state

RECORDS = Path(__file__).parent / "fixtures" / "turns"
USAGE = ns(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0)
JPEG = b"\xff\xd8 a picture of the screen"   # never decoded: the quick checks that look at it are refused
VIEW = "Notes window 'Shopping'\n  n1 text field 'Body' value ''\n  n2 button 'New Note'"


# ---------------------------------------------------------------- the model: recorded replies, streamed back
def text(t):
    return ns(type="text", text=t, citations=None)


def tool(i, name, inp):
    return ns(type="tool_use", id=f"toolu_{i}", name=name, input=inp)


def reply(*blocks, stop=None):
    stop = stop or ("tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn")
    return ns(content=list(blocks), stop_reason=stop, usage=USAGE, stop_details=None)


def events(msg):
    out = []
    for i, b in enumerate(msg.content):
        if b.type == "text":
            out.append(ns(type="content_block_start", index=i, content_block=text("")))
            for k in range(0, len(b.text), 24):
                out.append(ns(type="content_block_delta", index=i, delta=ns(type="text_delta", text=b.text[k:k + 24])))
        else:
            out.append(ns(type="content_block_start", index=i, content_block=ns(type=b.type, id=b.id, name=b.name,
                                                                                    input={})))
            out.append(ns(type="content_block_delta", index=i,
                          delta=ns(type="input_json_delta", partial_json=json.dumps(b.input))))
        out.append(ns(type="content_block_stop", index=i, content_block=b))
    return out


class Stream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(events(self.msg))

    def get_final_message(self):
        return self.msg


class Model:
    """The recorded replies, in order; a request past the last one fails the test. The small model's quick checks
    (create) are counted and fail, as they do offline, so the turn takes the same way every time."""

    def __init__(self, replies):
        self.replies, self.asked, self.quick = list(replies), 0, 0

    def create(self, **kw):
        self.quick += 1
        raise RuntimeError("no quick model in a replay")

    def stream(self, **kw):
        self.asked += 1
        assert self.replies, "the turn asked the model more often than the record has replies"
        return Stream(self.replies.pop(0))


# ---------------------------------------------------------------- the hands: a fixed screen, steps recorded
class Screen:
    """The screen watcher, without the screen: a frame arrives only when the fake hands act (the screen answered), so
    what the turn makes of the screen never depends on timing or on what is really on this Mac."""
    running, refused, last_error = True, None, None

    def __init__(self):
        self.ring = capture.FrameRing()

    def answer(self):
        self.ring.push(capture.Frame(time.monotonic(), 8, 8, JPEG, changed=True, changed_rect=[0, 0, 8, 8]))

    def fresh(self, after, timeout=5.0):
        return self.ring.newest()

    def __getattr__(self, name):          # start, stop, hurry: nothing to do
        return lambda *a, **k: None


class Hands:
    def __init__(self, screen):
        self.watcher = screen
        self.acts, self.extra_images, self.missed_click, self.during_act = [], [], False, None
        self.last_app, self.last_mode, self.last_pid = "Notes", "ax", 0

    def see(self, app="", find=""):
        return VIEW

    def front(self):
        return {"name": "Notes"}

    def act(self, steps, app=""):
        self.acts.append([dict(s) for s in steps])
        self.watcher.answer()
        if self.during_act:               # at a fixed point: after the step, before its result goes back
            self.during_act()
        return act_result.ActResult("done", f"{len(steps)} steps.", act_result.DONE, VIEW)

    def __getattr__(self, name):          # anything else of FastHands: a harmless no-op
        return lambda *a, **k: None


# ---------------------------------------------------------------- one turn
@pytest.fixture
def nova(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(axmenu, "menu_commands", lambda pid: [])    # never the real Mac's menus (an app may be open)
    monkeypatch.setattr(screen_run_view, "notify", lambda *a: None)  # the first screen look's notice: never a real one
    one = {"index": 1, "id": 1, "main": True, "name": "Built-in", "x": 0, "y": 0, "w": 1440, "h": 900}
    monkeypatch.setattr(screen_run_view, "screen_layout", lambda *a: {"displays": [one], "windows": [], "active": one,
                                                                      "pointer": one, "under_pointer": None})
    monkeypatch.setattr(nova_brain.recipes_mod, "Recipes",
                        lambda R=nova_brain.recipes_mod.Recipes: R(tmp_path / "recipes.json"))
    monkeypatch.setattr(nova_brain.hearing_mod, "Hearing",
                        lambda H=nova_brain.hearing_mod.Hearing: H(tmp_path / "hearing.json"))
    monkeypatch.setattr(screen_run.worktasks_mod, "TaskStore",
                        lambda T=screen_run.worktasks_mod.TaskStore: T(":memory:"))
    monkeypatch.setattr(screen_run.app_notes_mod, "AppNotes",
                        lambda A=screen_run.app_notes_mod.AppNotes: A(tmp_path / "app-notes.json"))
    model = Model([])
    client = ns(beta=ns(messages=model), messages=model)
    keys = ns(entries=[("anthropic", client)], client=client, label="main", vendor="anthropic",
              rotate=lambda: None, problem=None)
    args = ns(model="claude-opus-5-5", model_given=False, effort="low", fast=False, voice="alba", silence=None, key=None,
              no_overlay=True, no_proactive=True)
    b = nova_brain.Brain(args, keys, overlay_state.NullOverlay())
    b.capturer = Screen()
    b.fast = Hands(b.capturer)

    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    b.nova = n
    n.brain, n.overlay, n.fillers, n.no_name = b, overlay_state.NullOverlay(), [], False
    n.recent_said, n.hush, n.interrupt = deque(), threading.Event(), threading.Event()
    n.inject_lock, n.injected, n._ahead_running = threading.Lock(), [], False
    n.problem = lambda *a, **k: None
    n.audio = ns(flush=lambda: None, play=lambda *a: None)
    n.said = []
    n.cut_after = None                     # stop mid-turn: the user speaks over this many sentences

    def speak(q, cancel, wait=None):
        said = []
        while (s := q.get(timeout=10)) is not None:
            if isinstance(s, str):
                said.append(s)
                n.said.append(s)
                if n.cut_after is not None and len(said) >= n.cut_after:
                    n.interrupt.set()
                    return " ".join(said), True
        return " ".join(said), False
    n.speak_stream = speak
    n._say = n.said.append
    n.model = model
    return n


def run_turn(n, words, replies, cut_after=None):
    n.model.replies, n.cut_after = list(replies), cut_after
    n.brain.turn = Turn(Origin.VOICE)
    n.converse([{"type": "text", "text": words}])
    assert not n.model.replies, "the turn ended before using every recorded reply"
    return record(n)


def plain(block):
    b = block if isinstance(block, dict) else vars(block)
    kind = b.get("type")
    if kind == "text":
        return {"text": b["text"]}
    if kind == "tool_use":
        return {"tool": b["name"], "input": b["input"]}
    if kind == "tool_result":
        c = b.get("content")
        return {"result": c if isinstance(c, str) else [plain(x) for x in c]}
    if kind == "image":
        return {"image": True}
    return {kind: True}


def record(n):
    hist = [{"role": m["role"], "content": [plain(x) for x in m["content"]] if isinstance(m["content"], list)
             else m["content"]} for m in n.brain.history]
    return {"history": hist, "acts": n.brain.fast.acts, "spoken": n.said, "quick_checks": n.model.quick}


def check(case, got):
    path = RECORDS / f"{case}.json"
    if os.environ.get("NOVA_RECORD_TURNS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n")
    assert got == json.loads(path.read_text())


# ---------------------------------------------------------------- the cases
def test_a_chat_turn(nova):
    got = run_turn(nova, "How are you today?",
                   [reply(text("I'm well, thanks. The day is quiet so far, nothing waiting for you."))])
    check("chat", got)


def test_a_tool_turn(nova):
    got = run_turn(nova, "Put milk on my list.", [
        reply(tool(1, "tasks", {"action": "add", "title": "Buy milk"})),
        reply(text("Added milk to your list."))])
    check("tool", got)


def test_a_screen_task_turn(nova):
    got = run_turn(nova, "Write eggs in my shopping note.", [
        reply(text("Opening your note."), tool(1, "see", {"app": "Notes"})),
        reply(tool(2, "act", {"app": "Notes", "steps": [{"do": "click", "id": "n1"},
                                                        {"do": "type", "text": "eggs"}]})),
        reply(text("Eggs are in your shopping note."))])
    check("screen_task", got)


def test_a_stop_mid_turn(nova):
    got = run_turn(nova, "Tell me about the weather this week.", [
        reply(text("Monday is sunny. Tuesday brings rain in the afternoon. Wednesday clears up again."))],
        cut_after=1)
    check("stop", got)


def test_a_stop_during_a_screen_step(nova):
    nova.brain.fast.during_act = lambda: nova.halt("stop", "stop")       # the stop shortcut while a step runs
    got = run_turn(nova, "Write eggs in my shopping note.", [
        reply(text("On it."), tool(1, "act", {"app": "Notes", "steps": [{"do": "click", "id": "n1"}]}))])
    check("stop_in_step", got)
