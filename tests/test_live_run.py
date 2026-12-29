"""live.run() on a stand-in Nova object: start, a tool call through the real NovaAdapter, end on a sleep
request. This module plays the part of nova.py (USER_NAME, log, screenshot_jpeg, image_block)."""
import queue
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novakit.voice import live  # noqa: E402
from novakit.core.types import Origin, Turn
from novakit.voice.live.fake import FakeLiveBackend  # noqa: E402

USER_NAME = "Sam"
LOGS = []


def log(msg):
    LOGS.append(msg)


def screenshot_jpeg(max_side=1568, display_index=None):
    return None          # never captures the real screen in tests


def image_block(jpeg):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": ""}}


class Settings:
    def get(self):
        return {"live": {"provider": "fake", "speak": True}, "background_model": "m"}


class Brain:
    def __init__(self):
        self.settings = Settings()
        self.history, self.archived = [], []
        self.user_turns, self.turn, self.sleep_requested = 0, Turn(Origin.AGENT), True   # stale flag is reset

    def tools(self):
        return [{"name": "go_to_sleep", "description": "Sleep", "input_schema": {"type": "object", "properties": {}}}]

    def run_tool(self, name, inp):
        if name == "go_to_sleep":
            self.sleep_requested = True
            return "Going to sleep after this reply."
        return "?"

    def archive(self, kind, text, meta=None):
        self.archived.append((kind, text))


class Audio:
    def __init__(self):
        self.mic = queue.Queue()
        self.played = []

    def play(self, x):
        self.played.append(len(x))

    def flush(self):
        pass


class Overlay:
    def state(self, s):
        pass

    def caption(self, t):
        pass


class FakeNova:
    def __init__(self):
        self.brain, self.audio, self.overlay = Brain(), Audio(), Overlay()
        self.interrupt = threading.Event()
        self.busy = False

    def problem(self, key, msg, speak=False):
        pass


def test_run_until_sleep():
    n = FakeNova()
    be = FakeLiveBackend(script=[])
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("r", live.run(n, backend=be)), daemon=True)
    th.start()
    end = time.time() + 2
    while not be.tools and time.time() < end:
        time.sleep(0.01)
    assert [t.name for t in be.tools][0] == "go_to_sleep"
    from novakit.voice.live.base import LiveEvent
    be.push(LiveEvent("transcript_in", text="go to sleep", final=True))
    be.push(LiveEvent("audio_out", audio=b"\x00\x01" * 240, rate=24000))
    be.call("go_to_sleep", {}, "c1")
    th.join(3)
    assert out.get("r") == "asked to sleep"
    assert n.brain.user_turns == 1 and n.brain.turn.trusted
    assert ("user", "go to sleep") in n.brain.archived
    assert n.audio.played == [480]                       # 24 kHz resampled to Nova's 48 kHz
    assert getattr(n, "live_session", "x") is None


def test_run_reports_missing_key(monkeypatch):
    n = FakeNova()
    n.brain.settings.get = lambda: {"live": {"provider": "gemini"}}
    from novakit.brain.providers import keys
    monkeypatch.setattr(keys, "api_key", lambda vendor: None)
    r = live.run(n)
    assert r.startswith("could not start") and "GEMINI_API_KEY" in r
