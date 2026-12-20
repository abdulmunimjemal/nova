"""Scripted live backend for tests and offline benches (no network), port of Freefall live/fake.py.

It listens to the audio it is sent (energy VAD), and when an utterance ends (`silence_ms` of quiet after
speech) it waits `think_s` and calls the next scripted tools. Everything around it is real.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Iterator, Sequence

from .base import Frame, LiveEvent, ToolSpec, Usage, voiced

# Nova's version of Freefall's fixture: look, then check the outcome.
FIXTURE_SCRIPT: list[list[tuple[str, dict]]] = [
    [("see", {"find": "search field"})],
    [("check", {"question": "Is the search field focused?"})],
]


class FakeLiveBackend:
    max_fps = 1.0
    audio_rate = 24_000
    prefers_crops = False

    def __init__(self, model: str = "fixture", *, script=None, silence_ms: int = 300, think_s: float = 0.0):
        self.model = model or "fixture"
        self.name = f"fake:{self.model}"
        self.script = list(script if script is not None else FIXTURE_SCRIPT)
        self.silence_s = silence_ms / 1000
        self.think_s = think_s
        self.q: queue.Queue[LiveEvent] = queue.Queue()
        self.frames: list[tuple[Frame, str]] = []
        self.texts: list[str] = []
        self.reconnects = 0
        self.results: list[tuple[str, str, dict]] = []
        self.system = ""
        self.tools: list[ToolSpec] = []
        self.audio_bytes = 0
        self.interrupts = 0
        self._speaking = False
        self._quiet_s = 0.0
        self._utterance = 0
        self._calls = 0
        self.idle_s = 0.0

    def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        self.system = system
        self.tools = list(tools)

    def send_audio(self, pcm: bytes, rate: int) -> None:
        self.audio_bytes += len(pcm)
        dur = len(pcm) / 2 / rate
        if voiced(pcm):
            if not self._speaking:
                self._speaking = True
                self.q.put(LiveEvent("activity", active=True))
            self._quiet_s = 0.0
            return
        if not self._speaking:
            return
        self._quiet_s += dur
        if self._quiet_s >= self.silence_s:
            self._speaking = False
            self.q.put(LiveEvent("activity", active=False))
            self.q.put(LiveEvent("transcript_in", text=f"(utterance {self._utterance + 1})", final=True))
            if self._utterance < len(self.script):
                threading.Thread(target=self._respond, args=(self.script[self._utterance],), daemon=True).start()
            self._utterance += 1

    def call(self, name: str, args: dict, call_id: str | None = None) -> str:
        """Inject one tool call now (tests)."""
        self._calls += 1
        cid = call_id or f"call_{self._calls}"
        self.q.put(LiveEvent("tool_call", call_id=cid, name=name, args=dict(args)))
        return cid

    def push(self, ev: LiveEvent) -> None:
        self.q.put(ev)

    def _respond(self, calls) -> None:
        if self.think_s:
            time.sleep(self.think_s)
        for name, args in calls:
            self.call(name, args)
        self.q.put(LiveEvent("turn_complete"))

    def send_frame(self, frame: Frame, note: str = "") -> bool:
        self.frames.append((frame, note))
        return True

    def send_text(self, text: str) -> None:
        self.texts.append(text)
        self.q.put(LiveEvent("transcript_out", text="ok"))
        self.q.put(LiveEvent("turn_complete"))

    def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        self.results.append((call_id, name, result))
        self.q.put(LiveEvent("usage", usage=Usage()))

    def interrupt(self) -> None:
        self.interrupts += 1

    def events(self) -> Iterator[LiveEvent]:
        while True:
            ev = self.q.get()
            yield ev
            if ev.kind == "closed":
                return

    def close(self) -> None:
        self.q.put(LiveEvent("closed"))


def create(model: str, *, api_key: str | None = None, base_url: str = "", **kw) -> FakeLiveBackend:
    kw.pop("voice", None)
    kw.pop("speak", None)
    kw.pop("connector", None)
    return FakeLiveBackend(model or "fixture", **kw)
