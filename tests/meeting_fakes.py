"""Stand-ins for a meeting's parts: a clock that is moved by hand, scripted models, and sound that is never there."""
import time
from datetime import datetime
from types import SimpleNamespace as NS

from novakit.assistant.meeting.model import Model
from novakit.assistant.meeting.session import Meetings, Parts
from novakit.brain.memory.wiki import Wiki
from novakit.core.store import Store


class Clock:
    def __init__(self, t=1_790_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Audio:
    """No sound; .open is the piece being said, as (sound, seconds, when it began)."""

    def __init__(self, app, on_piece, on_problem=None, on_gap=None, log=None):
        self.app, self.on_piece, self.on_problem, self.open, self.on = app, on_piece, on_problem, None, False

    def start(self):
        self.on = True
        return True

    def stop(self):
        self.on = False

    def open_piece(self):
        return self.open


class Client:
    """A model that answers from a list: text, an exception, or a function of the request."""

    def __init__(self, answers=(), default="ok"):
        self.answers, self.default, self.calls = list(answers), default, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        a = self.answers.pop(0) if self.answers else self.default
        if callable(a):
            a = a(kw)
        if isinstance(a, Exception):
            raise a
        return Stream(a)


class Stream:
    def __init__(self, text):
        self.text = text

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def text_stream(self):
        for i, w in enumerate(self.text.split(" ")):
            yield (" " if i else "") + w

    def get_final_message(self):
        return NS(content=[], usage=NS(input_tokens=100, output_tokens=10, cache_read_input_tokens=0,
                                       cache_creation_input_tokens=0, cost=0.001), web_searches=[])


def prompt(call) -> str:
    """Everything one request says, as one text."""
    return "\n".join(b["text"] for b in call["messages"][0]["content"] if b["type"] == "text") \
        if isinstance(call["messages"][0]["content"], list) else call["messages"][0]["content"]


def make(tmp_path, client=None, choose=None, pages=False, **meeting_settings):
    """(Meetings, what it needs) with everything faked; nothing runs by itself: call tick()."""
    client = client or Client()
    sent, told, clock = [], [], Clock()
    parts = Parts(settings={"meetings": {"auto_help": "off", **meeting_settings}}, store=Store(tmp_path / "nova.db").meetings,
                  model=lambda: Model(lambda: client, lambda: "openrouter", lambda: "fast", lambda: "smart"),
                  transcribe=lambda audio: audio, publish=lambda kind, data: sent.append((kind, data)), user=lambda: "Sam",
                  audio=Audio, clock=clock, log=lambda *_: None, **({"choose": choose} if choose else {}))
    parts.notice = lambda text, mid: told.append(text)
    ms = Meetings(parts, Wiki(tmp_path / "wiki") if pages else None)
    return NS(ms=ms, parts=parts, client=client, sent=sent, told=told, clock=clock, store=parts.store,
              kinds=lambda kind: [d for k, d in sent if k == kind])


def event(x, minutes=10, title="Website launch", people=("Sam", "Maya"), **more):
    """A calendar event that starts in so many minutes."""
    at = [datetime.fromtimestamp(x.clock() + m * 60).astimezone().isoformat() for m in (minutes, minutes + 30)]
    return {"id": title, "title": title, "start": at[0], "end": at[1], "attendees": list(people), "link": "https://example.com/join", **more}


def held(x, title, text, day=1, **more):
    """A finished meeting some days ago, with these lines."""
    mid = x.store.create(title=title, started=x.clock() - day * 86400, ended=x.clock() - day * 86400 + 600, state="done", app="zoom.us",
                         **more)
    x.store.add_lines(mid, [{"id": i, "t0": i * 10, "t1": i * 10 + 5, "channel": "them", "text": t} for i, t in enumerate(text, 1)])
    return mid


def until(ready, seconds=5.0):
    end = time.monotonic() + seconds
    while not ready() and time.monotonic() < end:
        time.sleep(0.005)
    assert ready()
