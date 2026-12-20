"""The always-on Live session: one realtime model hears the user and watches the screen; its function calls
run Nova's own tools. Port of Freefall src/freefall/live/agent.py (LiveAgent), adapted to Nova:

    mic (16 kHz, echo-cancelled) ---------+
    screen frames (change-gated, <= fps) -+--> LiveBackend (Gemini Live / OpenAI Realtime)
                                          |        | tool calls            | transcripts, audio
                                          |        v                       v
                                          |  Nova tools (see, act, open_app, ...)   speaker, captions
                                          |  check (yes/no verifier) / say / task (hand-off to the brain)

Freefall's act/find/draw verbs become Nova's own direct tools (see gives element ids, act uses them), so
every action goes through the same safety gate and approval rules as a spoken turn. `check` is Freefall's
fast yes/no verifier, `task delegate` hands long or multi-app jobs to Nova's main brain while the live
model keeps talking, and a note comes back when the job ends.

Nova talks to this module through an adapter (NovaAdapter below, or a fake in tests). Nothing here
touches the microphone, speakers or screen directly.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable

from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.hands import displays

from . import frames as framesmod
from .base import Frame, LiveBackend, LiveEvent, ToolSpec, Usage, float_to_pcm16, voiced
from novakit.voice.live import base
from novakit.brain import providers     # the swappable provider layer

MIC_RATE = 16_000
MIC_CHUNK_S = 0.1                 # 100 ms audio messages
CHECK_TIMEOUT_S = 8.0             # Freefall tool_check: asyncio.timeout(8)
CHECK_SETTLE_S = 0.15             # look at a frame taken after the last action
MAX_ACT_LINES = 12                # Freefall: lines[:12]
RESULT_CHARS = 6000
ANSWERED_KEEP = 64                # answers kept by call id, so a resent call never runs twice
NOTE_CHARS = 500
# Tools that act on the screen or the outside world: one at a time, and refused while a handed-over job
# owns the turn (Freefall live_turn).
ACTING_TOOLS = {"act", "open_app", "open_url", "browser", "spotlight", "guide", "send_draft", "draft_email"}
# Nova tools that make no sense inside Live (Live is already the voice session).
HIDDEN_TOOLS = {"show_window"}

LIVE_PROMPT = """You are Nova, a voice and screen assistant on {user}'s Mac. You hear {user} live and see the screen as a video (about one frame per second; the newest frame is the current screen).

Act with tools as soon as the request is clear, even mid-sentence; harmless steps need no permission. Keep spoken replies to a few words and never read out coordinates or element ids.

Tools:
- see and act: see lists what is on screen with element ids; act runs steps on those ids. Look before you act, and use see with find to locate one element.
- The other tools (apps, browser, email, calendar, tasks, memory, settings) work exactly as in a normal conversation, with the same safety rules: anything that sends, posts, pays or deletes needs {user}'s spoken yes first.
- check(question): yes or no question about the current screen, answered by a fast verifier. Use it to confirm an outcome instead of guessing.
- say(text): show a short message on screen (for things {user} must read).
- task(op, text): op "delegate" hands long or multi-app jobs to Nova's main planner (it works while you keep talking; you get a note when it ends), "add" notes a task for later, "status" lists tasks, "stop" stops the delegated job.

If a tool fails, fix it or tell {user} in a few words. If {user} corrects you, follow the correction. Spelled letters ("J E V") mean that exact word. If speech is clearly not meant for you (a call, someone else in the room), stay quiet."""

LIVE_TOOLS = [
    ToolSpec("check",
             "Ask a fast verifier a yes/no question about the current screen, e.g. 'Does the result list show Jev?'.",
             {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}),
    ToolSpec("say", "Show a short message to the user on screen.",
             {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}),
    ToolSpec("task",
             "Task list and delegation. op: delegate (the main planner runs a long job in the background), add, "
             "status, stop.",
             {"type": "object", "properties": {
                 "op": {"type": "string", "enum": ["delegate", "add", "status", "stop"]},
                 "text": {"type": "string"}}, "required": ["op"]}),
]

CHECK_SYSTEM = ("You answer one yes/no question about a screenshot. Reply with JSON only, exactly "
                '{"probability": P} where P is the probability from 0 to 1 that the answer is yes.')


@dataclass
class LiveMetrics:
    started_t: float = 0.0
    frames_sent: int = 0
    frames_skipped: int = 0
    crops_sent: int = 0
    audio_s: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    decisions: int = 0
    interrupts: int = 0
    errors: list[str] = field(default_factory=list)


def nova_tool_specs(tools: list[dict]) -> list[ToolSpec]:
    """Nova's tool dicts (name, description, input_schema) -> live function declarations."""
    out = []
    taken = {t.name for t in LIVE_TOOLS}
    for t in tools:
        name, schema = t.get("name"), t.get("input_schema")
        if not name or not isinstance(schema, dict) or name in HIDDEN_TOOLS or name in taken:
            continue
        out.append(ToolSpec(name, str(t.get("description") or "")[:1000], schema))
    return out


def result_text(out: Any) -> str:
    """A Nova tool result (string, or content blocks with images) as plain text."""
    if isinstance(out, str):
        return out
    if isinstance(out, list):
        parts = []
        for b in out:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(str(b.get("text") or ""))
            elif isinstance(b, dict) and b.get("type") == "image":
                parts.append("[screenshot taken; the live video shows the screen]")
        return "\n".join(parts)
    return str(out)


def tool_failed(text: str) -> bool:
    t = (text or "").strip()
    return (not t) or t.startswith(("Refused", "Error", "Unknown tool", "Could not", "Not available"))


def parse_probability(text: str) -> float | None:
    """{"probability": 0.8} (or a bare yes/no) -> probability, None when unreadable (Freefall structured.py:
    a malformed answer is no answer)."""
    s = (text or "").strip()
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        try:
            v = json.loads(m.group(0)).get("probability")
            if type(v) in (int, float) and 0 <= v <= 1:
                return float(v)
        except (ValueError, AttributeError):
            return None
        return None
    low = s.lower().strip(" .!")
    return 1.0 if low == "yes" else 0.0 if low == "no" else None


class LiveSession:
    """One live conversation. start() connects and starts the pumps; stop() ends it; wait() blocks."""

    def __init__(self, adapter, backend: LiveBackend, *, keepalive_s: float = 60.0, idle_gap_s: float = 3.0,
                 busy_hold_s: float = 4.0, crop_below: float = 0.3, speak: bool = True,
                 clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] | None = None):
        self.a = adapter
        self.backend = backend
        self.keepalive_s = keepalive_s
        # Frame pacing: the backend's max fps while the user speaks or a tool runs, one frame per
        # idle_gap_s otherwise.
        self.idle_gap_s = idle_gap_s
        self.busy_hold_s = busy_hold_s
        self.crop_below = crop_below
        self.speak = speak
        self.clock = clock
        self.log = log or (lambda m: None)
        self.metrics = LiveMetrics()
        self.trace: list[dict] = []
        self.last_voice_t = -1e9
        self.last_tool_t = -1e9
        self.last_act_t: float | None = None
        self.agent_text = ""
        self.user_text = ""
        self.user_committed = True
        self.closed = threading.Event()
        self.act_lock = threading.Lock()
        self._running: dict[str, threading.Thread] = {}
        self._cancelled: set[str] = set()
        self._answered: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.repeated_calls = 0
        self.threads: list[threading.Thread] = []
        self.job: dict | None = None       # the handed-over job: {"id", "text", "state", "note", "thread"}
        self._job_seq = 0
        self.stop_reason = ""

    # ------------------------------------------------------------ lifecycle
    def tools(self) -> list[ToolSpec]:
        return nova_tool_specs(self.a.tools()) + LIVE_TOOLS

    def start(self) -> None:
        self.backend.connect(LIVE_PROMPT.format(user=self.a.user_name), self.tools())
        self.metrics.started_t = self.clock()
        for target, name in ((self._events, "live-events"), (self._audio, "live-audio"),
                             (self._frames, "live-frames")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self.threads.append(t)
        self.a.state("listening")
        self.log(f"(live session on: {self.backend.name})")

    def stop(self, reason: str = "stopped") -> None:
        if self.closed.is_set():
            return
        self.stop_reason = self.stop_reason or reason
        self.closed.set()
        try:
            self.backend.close()
        except Exception:
            pass
        self.log(f"(live session off: {self.stop_reason})")

    def wait(self, timeout: float | None = None) -> bool:
        return self.closed.wait(timeout)

    # ------------------------------------------------------------ pumps
    def _audio(self) -> None:
        buf, need = [], int(MIC_RATE * MIC_CHUNK_S)
        have = 0
        while not self.closed.is_set():
            if self.a.should_stop():
                self.stop("asked to sleep")
                return
            frame = self.a.read_mic(0.2)
            if frame is None:
                continue
            buf.append(frame)
            have += len(frame)
            if have < need:
                continue
            import numpy as np
            pcm = float_to_pcm16(np.concatenate(buf))
            buf, have = [], 0
            self.metrics.audio_s += len(pcm) / 2 / MIC_RATE
            if voiced(pcm):
                self.last_voice_t = self.clock()
            try:
                self.backend.send_audio(pcm, MIC_RATE)
            except Exception as e:
                self._error(f"audio: {e}")
                if self.closed.is_set():
                    return

    def frame_gap(self) -> float:
        now = self.clock()
        busy = now - self.last_voice_t < 1.0 or now - self.last_tool_t < self.busy_hold_s or bool(self._running)
        fast = 1.0 / max(0.05, self.backend.max_fps)
        return fast if busy else max(fast, self.idle_gap_s)

    def _frames(self) -> None:
        prev, last_sent, seq = None, -1e9, 0
        while not self.closed.is_set():
            # Wait out the gap, but wake early when the user starts talking.
            while not self.closed.is_set() and (wait := self.frame_gap() - (self.clock() - last_sent)) > 0:
                time.sleep(min(wait, 0.1))
            if self.closed.is_set():
                return
            holder = [prev]
            if self.send_one_frame(holder, seq):
                last_sent = self.clock()
            else:
                time.sleep(0.2)
            prev = holder[0]
            seq += 1

    def send_one_frame(self, prev_holder: list, seq: int = 0) -> bool:
        """Capture, change-gate and send one frame. prev_holder[0] is the last sent frame's luma."""
        jpeg = self.a.screenshot()
        if not jpeg:
            return False
        cur = framesmod.luma(jpeg)
        prev = prev_holder[0]
        frac, box = framesmod.diff_box(prev, cur) if cur is not None else (1.0, (0, 0, 0, 0))
        idle = getattr(self.backend, "idle_s", 0.0) or 0.0
        if box is None:
            if idle <= self.keepalive_s:
                self.metrics.frames_skipped += 1
                return False
            frac, box = 1.0, (0, 0, cur[1], cur[2])      # keepalive: whole frame past the idle timer
        w, h = (cur[1], cur[2]) if cur is not None else (0, 0)
        send, note = Frame(jpeg, w, h, t=self.clock(), seq=seq), ""
        if self.backend.prefers_crops and prev is not None and frac < self.crop_below and cur is not None:
            c = framesmod.crop(jpeg, box, w, h)
            if c is not None:
                data, (x0, y0, cw, ch) = c
                send = Frame(data, cw, ch, t=send.t, seq=seq, meta={"crop": [x0, y0, cw, ch]})
                note = (f"Screen update: only the region x={x0} y={y0} w={cw} h={ch} of the {w}x{h} screen "
                        "changed; this image is that region.")
        try:
            ok = self.backend.send_frame(send, note)
        except Exception as e:
            self._error(f"frame: {e}")
            return False
        if ok:
            self.metrics.frames_sent += 1
            if "crop" in send.meta:
                self.metrics.crops_sent += 1
            prev_holder[0] = cur
        return ok

    def _events(self) -> None:
        try:
            for ev in self.backend.events():
                if ev.kind == "closed":
                    break
                try:
                    self.on_event(ev)
                except Exception as e:
                    self._error(f"{type(e).__name__}: {e}")
        finally:
            self.stop("the live connection closed")

    def _error(self, text: str) -> None:
        if not self.closed.is_set():
            self.metrics.errors.append(text[:200])
            self.log(f"  [live] {text[:200]}")

    # ------------------------------------------------------------ events
    def _commit_user(self) -> None:
        """One finished user utterance: counts as a user turn for Nova's approval rules."""
        if not self.user_committed and self.user_text.strip():
            self.user_committed = True
            self.a.user_said(self.user_text.strip())

    def on_event(self, ev: LiveEvent) -> None:
        if ev.kind == "tool_call":
            self._commit_user()
            with self._lock:
                if ev.call_id and (ev.call_id in self._running or ev.call_id in self._answered):
                    # The same call again (a reconnect that resends it): never a second click.
                    self.repeated_calls += 1
                    answered = self._answered.get(ev.call_id)
                    if answered is None:
                        return
                else:
                    answered = None
                    t = threading.Thread(target=self._tool, args=(ev,), daemon=True)
                    if ev.call_id:
                        self._running[ev.call_id] = t
            if answered is not None:
                self._reply(ev, answered)
                return
            t.start()
        elif ev.kind == "tool_cancel":
            for cid in ev.args.get("ids") or ():
                if str(cid) in self._running:
                    self._cancelled.add(str(cid))
        elif ev.kind == "transcript_in":
            if self.user_committed:
                self.user_text, self.user_committed = "", False
            self.user_text = ev.text if ev.final else self.user_text + ev.text
            if ev.final:
                self._commit_user()
        elif ev.kind == "transcript_out":
            self._commit_user()
            self.agent_text += ev.text
            self.a.caption(self.agent_text[-60:])
        elif ev.kind == "audio_out":
            if self.speak and ev.audio:
                self.a.play(ev.audio, ev.rate)
        elif ev.kind == "activity":
            if ev.active:
                self.a.flush_audio()             # barge-in: stop talking at once
                self.a.state("listening")
            else:
                self.a.state("thinking")
        elif ev.kind == "interrupted":
            self.agent_text = ""
            self.metrics.interrupts += 1
            self.a.flush_audio()
        elif ev.kind == "turn_complete":
            self._commit_user()
            if self.agent_text.strip():
                self.a.said(self.agent_text.strip())
            self.agent_text = ""
            self.a.state("listening")
        elif ev.kind == "usage" and ev.usage:
            self.metrics.usage.add(ev.usage)
        elif ev.kind == "error":
            self._error(ev.text)

    # ------------------------------------------------------------ tools
    def _tool(self, ev: LiveEvent) -> None:
        t0 = self.clock()
        self.last_tool_t = t0
        try:
            result = self.run_tool(ev.name, dict(ev.args or {}))
        except Exception as e:
            result = {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
        done = self.clock()
        self.last_tool_t = done
        self.metrics.tool_calls.append({"t": t0, "done_t": done, "name": ev.name, "ok": bool(result.get("ok", True))})
        with self._lock:
            self._running.pop(ev.call_id, None)
            cancelled = ev.call_id in self._cancelled
            self._cancelled.discard(ev.call_id)
        if cancelled:
            # The model withdrew the call: no answer, and never run again.
            self._remember(ev.call_id, {"ok": False, "error": "cancelled"})
            return
        self._reply(ev, result)

    def _remember(self, cid: str, result: dict) -> None:
        if not cid:
            return
        with self._lock:
            self._answered[cid] = result
            while len(self._answered) > ANSWERED_KEEP:
                self._answered.pop(next(iter(self._answered)))

    def _reply(self, ev: LiveEvent, result: dict) -> None:
        self._remember(ev.call_id, result)
        if self.closed.is_set():
            return
        try:
            self.backend.send_tool_result(ev.call_id, ev.name, result)
        except Exception as e:
            self._error(f"tool reply: {e}")

    def run_tool(self, name: str, args: dict) -> dict:
        if name == "check":
            return self.tool_check(str(args.get("question") or ""))
        if name == "say":
            return self.tool_say(str(args.get("text") or ""))
        if name == "task":
            return self.tool_task(str(args.get("op") or "status"), str(args.get("text") or ""))
        if name not in {t.name for t in nova_tool_specs(self.a.tools())}:
            return {"ok": False, "error": f"unknown tool {name}"}
        if name in ACTING_TOOLS and self.job_running():
            return {"ok": False, "error": "busy: the planner is working on a handed-over job (task stop to cancel it)"}
        if name == "act" and isinstance(args.get("steps"), list):
            args["steps"] = args["steps"][:MAX_ACT_LINES]
        acting = name in ACTING_TOOLS
        if acting and not self.act_lock.acquire(timeout=0.05):
            return {"ok": False, "error": "busy: another action is running"}
        try:
            out = result_text(self.a.run_tool(name, args))
        finally:
            if acting:
                self.act_lock.release()
                self.last_act_t = self.clock()
        text = out[:RESULT_CHARS] + (" ...(cut)" if len(out) > RESULT_CHARS else "")
        return {"ok": not tool_failed(out), "result": text}

    def tool_check(self, question: str) -> dict:
        if self.last_act_t is not None:
            wait = self.last_act_t + CHECK_SETTLE_S - self.clock()
            if wait > 0:
                time.sleep(min(wait, 1.2))
        jpeg = self.a.screenshot()
        if not jpeg:
            return {"ok": False, "error": "no screen frame"}
        box: dict = {}

        def ask():
            try:
                box["p"] = self.a.check(question or "Is the task done?", jpeg)
            except Exception as e:
                box["err"] = f"{type(e).__name__}"
        th = threading.Thread(target=ask, daemon=True)
        th.start()
        th.join(CHECK_TIMEOUT_S)
        self.metrics.decisions += 1
        p = box.get("p")
        if th.is_alive():
            return {"ok": False, "error": "the verifier took too long"}
        if p is None:
            return {"ok": False, "error": "no answer" + (f" ({box['err']})" if box.get("err") else "")}
        return {"ok": True, "answer": "yes" if p >= 0.5 else "no", "probability": round(p, 2)}

    def tool_say(self, text: str) -> dict:
        self.a.show(text[:300])
        return {"ok": True}

    # ------------------------------------------------------------ hand-off
    def job_running(self) -> bool:
        j = self.job
        return bool(j and j["state"] == "running")

    def tool_task(self, op: str, text: str) -> dict:
        if op == "delegate":
            if not text.strip():
                return {"ok": False, "error": "delegate needs text"}
            if self.job_running() or self.a.busy():
                return {"ok": False, "error": "busy, stop the active task first"}
            self._job_seq += 1
            job = {"id": self._job_seq, "text": text.strip()[:2000], "state": "running", "note": ""}
            self.job = job

            def work():
                try:
                    note = self.a.handoff(job["text"])
                    job["state"], job["note"] = ("stopped" if job["state"] == "stopping" else "done"), note or ""
                except Exception as e:
                    job["state"], job["note"] = "failed", f"{type(e).__name__}: {e}"[:300]
                if not self.closed.is_set():
                    try:
                        self.backend.send_text(
                            f"[Nova note] Handed-over task #{job['id']} ended ({job['state']}): {job['note']}"[:NOTE_CHARS])
                    except Exception as e:
                        self._error(f"note: {e}")
            th = threading.Thread(target=work, name="live-handoff", daemon=True)
            job["thread"] = th
            th.start()
            return {"ok": True, "task_id": job["id"], "state": "running",
                    "note": "the planner is working; you will get a note when it ends"}
        if op == "add":
            if not text.strip():
                return {"ok": False, "error": "add needs text"}
            out = result_text(self.a.run_tool("tasks", {"action": "add", "title": text.strip()[:300]}))
            return {"ok": not tool_failed(out), "result": out}
        if op == "stop":
            if self.job_running():
                self.job["state"] = "stopping"
            self.a.stop_job()
            return {"ok": True}
        listed = result_text(self.a.run_tool("tasks", {"action": "list"}))
        j = self.job
        cur = {"task_id": j["id"], "state": j["state"], "text": j["text"][:200]} if j else None
        return {"ok": True, "delegated": cur, "tasks": listed[:2000]}

    # ------------------------------------------------------------ report
    def summary(self) -> dict:
        m = self.metrics
        mins = max(1e-6, (self.clock() - m.started_t) / 60)
        return {"provider": self.backend.name, "frames_sent": m.frames_sent,
                "frames_per_min": round(m.frames_sent / mins, 1), "crops_sent": m.crops_sent,
                "audio_s": round(m.audio_s, 1), "tool_calls": len(m.tool_calls),
                "usage": dict(m.usage.__dict__), "cost_usd": round(m.usage.cost(self.backend.model), 5),
                "decisions": m.decisions, "interrupts": m.interrupts, "errors": m.errors[-5:]}


# ---------------------------------------------------------------- the Nova side
def nova_module(nova):
    """Nova's helpers the adapter uses: USER_NAME, log, screenshot_jpeg, image_block. A stand-in Nova (the
    tests) brings its own in its module; the real Nova's live in novakit."""
    mod = sys.modules.get(type(nova).__module__)
    if mod is not None and hasattr(mod, "screenshot_jpeg"):
        return mod
    return SimpleNamespace(USER_NAME=user_profile.name(), log=log, screenshot_jpeg=displays.screenshot_jpeg,
                           image_block=displays.image_block)


class NovaAdapter:
    """Connects a LiveSession to a running Nova object (novakit/app/runtime.py). Only attribute access, no edits."""

    def __init__(self, nova, settings: dict | None = None):
        self.nova = nova
        self.brain = nova.brain
        self.live = (settings or {}).get("live") or {}
        self.mod = nova_module(nova)   # the running module: USER_NAME, screenshot_jpeg, image_block, log
        self.user_name = getattr(self.mod, "USER_NAME", "the user")
        self._played_any = False

    # tools
    def tools(self) -> list[dict]:
        return self.brain.tools()

    def run_tool(self, name, inp):
        return self.brain.run_tool(name, inp)

    def user_said(self, text: str) -> None:
        b = self.brain
        b.user_turns += 1
        b.turn_from_user = True
        b.archive("user", text)
        self.mod.log(f"you (live): {text}")

    def said(self, text: str) -> None:
        self.brain.archive("nova", text)
        self.mod.log(f"  nova (live): {text}")

    # audio
    def read_mic(self, timeout: float):
        import queue as _q
        try:
            return self.nova.audio.mic.get(timeout=timeout)
        except _q.Empty:
            return None

    def play(self, pcm: bytes, rate: int) -> None:
        import numpy as np
        out = base.pcm16_to_float(base.resample_pcm16(pcm, rate, 48_000))
        if out.size:
            self.nova.overlay.state("speaking")
            self.nova.audio.play(out.astype(np.float32))

    def flush_audio(self) -> None:
        try:
            self.nova.audio.flush()
        except Exception:
            pass

    # screen and display
    def screenshot(self) -> bytes | None:
        return self.mod.screenshot_jpeg(max_side=1280)

    def caption(self, text: str) -> None:
        try:
            self.nova.overlay.caption(text)
        except Exception:
            pass

    def show(self, text: str) -> None:
        self.caption(text)

    def state(self, name: str) -> None:
        try:
            self.nova.overlay.state(name)
        except Exception:
            pass

    def should_stop(self) -> bool:
        return bool(getattr(self.brain, "sleep_requested", False))

    # verifier
    def check(self, question: str, jpeg: bytes) -> float | None:
        client, model = self._check_client()
        msg = client.messages.create(
            model=model, max_tokens=60, system=CHECK_SYSTEM,
            messages=[{"role": "user", "content": [self.mod.image_block(jpeg), {"type": "text", "text": question}]}])
        text = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
        return parse_probability(text)

    def _check_client(self):
        vendor = (self.live.get("check_provider") or "").strip()
        model = (self.live.get("check_model") or "").strip()
        if vendor:
            return providers.get_client(vendor, model=model or None), model or None
        st = self.brain.settings.get()
        return self.nova.keys.client, model or st.get("background_model") or self.nova.args.model

    # hand-off to the main brain
    def busy(self) -> bool:
        return bool(getattr(self.nova, "busy", False))

    def handoff(self, text: str) -> str:
        """Run one full Nova turn on the planner (main brain, all tools, its own voice) and return its last
        words as the note for the live model."""
        n = self.nova
        b = self.brain
        b.turn_from_user = True
        n.converse([{"type": "text", "text": f"[handed over from the live voice session] {text}"}])
        for m in reversed(b.history):
            if m.get("role") == "assistant":
                c = m.get("content")
                if isinstance(c, str):
                    return c[:400]
                parts = [getattr(x, "text", None) or (x.get("text") if isinstance(x, dict) else None) for x in c or []]
                return " ".join(p for p in parts if p)[:400]
        return ""

    def stop_job(self) -> None:
        self.nova.interrupt.set()
        try:
            self.brain.drop_approval("stop")          # a yes after a stop approves nothing
        except Exception:
            pass
        try:
            self.nova.audio.flush()
        except Exception:
            pass
