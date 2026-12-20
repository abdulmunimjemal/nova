"""Nova speed bench: from the end of speech to what the user sees and hears. Port of Freefall's
scripts/bench_speed.py (BENCHMARKS.md, "Speed" and "End of speech").

    .venv/bin/python -I bench/speed_bench.py                    # 30 runs per scenario, seed 1
    .venv/bin/python -I bench/speed_bench.py --runs 5 --scenario search
    .venv/bin/python -I bench/speed_bench.py --busy-screen      # an animated ticker in the app
    .venv/bin/python -I bench/speed_bench.py --replay           # end of speech only (hum, cough, pauses)
    .venv/bin/python -I bench/speed_bench.py --save-baseline speed

No microphone, no screen, no model, no network, no real input. Each run plays a spoken request
(bench/fixtures/voice, 16 kHz WAVs made on this Mac with macOS `say` the first time a bench needs them;
they are not in the repository) with seeded room
noise, 32 ms frame by frame, into Nova's real Listener (novakit/voice/listen/listener.py: the end-of-speech detector
with its 0.5 s end of speech and the early transcript it starts at the first short pause). The frames
before the last half second of speech are handed over as fast as the Listener takes them; from
there on they arrive in real time, like the microphone. Then Nova's own main-loop steps run in
this process: the 0.6 s wait for the early transcript, the hearing corrections (hearing.Hearing on
a scratch file), the wake word (wake.wake_match), the instant commands (instant.instant_command,
and for "click <name>" the real FastHands.click_name decision on the simulated app), the stop and
sleep words (wake.local_command), the action words that attach the app's view, and the safety
rules for every action (novakit.safety.rules.check_action). Speech to text and the model are stand-ins with
fixed seeded latencies (Freefall's numbers), and the app is simulated (Freefall's FixtureApp: a
search field, a Search button, a result label), so every number is a property of Nova's own
pipeline under those stated latencies.

Clocks, in ms from the end of speech (the last voiced 20 ms of the recording, Freefall's rule):

  endpoint     the Listener ended the utterance
  transcript   the text was ready (the early transcript, or a full transcription)
  feedback     the first thing Nova shows or does for this request: the "thinking" state, an
               instant action, or a spoken answer
  action       the simulated app acknowledged the first command that acts
  answer       the first sentence Nova would speak
  done         the request finished

--live-model (off by default) makes one real model call for the "answer" scenario's first run,
only when an API key file exists, and uses its time to the first token. It costs a little money.
"""
from __future__ import annotations

import argparse
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench"))
import benchlib  # noqa: E402
from novakit.voice.listen import listener as nova_listener  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402
from novakit.voice.listen import wake as nova_wake  # noqa: E402

FIX = ROOT / "bench" / "fixtures" / "voice"
RATE, FRAME = 16000, 512                 # listener.MIC_RATE, listener.FRAME: 32 ms frames
SPEC_WAIT_S = 0.6                        # Nova's main loop (novakit/app/loop.py): wait this long for the early transcript
SIM_PID = -4242                          # the simulated app's pid (no process has it)

# The simulated FixtureApp, top-left points (Freefall's frame pixels).
FIELD = {"x": 40, "y": 120, "w": 612, "h": 48}
BUTTON = {"x": 668, "y": 120, "w": 132, "h": 48}
LABEL = {"x": 40, "y": 220, "w": 360, "h": 16}
TICKER = {"x": 24, "y": 520, "w": 200, "h": 16}


# ------------------------------------------------------------------ hard guard
def block_real_input():
    """Whatever code path runs in this process, no keystroke or click can leave it."""
    def _blocked(*a, **k):
        raise RuntimeError("the bench never posts real input")

    try:
        import Quartz
        for name in ("CGEventPost", "CGEventPostToPid", "CGEventPostToPSN"):
            setattr(Quartz, name, _blocked)
    except Exception:
        pass
    try:
        from novakit.hands import axpost
        for name in ("CGEventPost", "CGEventPostToPid", "CGEventPostToPSN"):
            setattr(axpost.Q, name, _blocked)
    except Exception:
        pass


# ------------------------------------------------------------------ scenarios
@dataclass(frozen=True)
class Scenario:
    name: str
    transcript: str          # what the stand-in speech to text returns (Freefall's)
    turns: tuple             # the scripted model's turns, each a tuple of ("act", steps), ("say", text),
    #                          ("see", None) (read the app as text) or ("look", None) (a screenshot)
    expect: str


SCENARIOS = {s.name: s for s in (
    Scenario("search", "Type Jev into the search field, then press the Search button.",
             ((("act", ({"do": "type", "id": "e1", "text": "Jev"}, {"do": "click", "id": "e2"})),), ()), "search"),
    # Nova's turn carries the window list but not the app's controls (no action word), so the model
    # reads the app first (the see tool), then answers.
    Scenario("answer", "What does the result label say?", ((("see", None),), (("say", "It says No search yet."),)),
             "answer"),
    Scenario("scroll", "Scroll down.", ((),), "scroll"),
    Scenario("find", "Open the find bar.", ((("act", ({"do": "key", "keys": "cmd+f"},)),), ()), "find"),
    Scenario("click", "Click the Search button.", ((("act", ({"do": "click", "id": "e2"},)),), ()), "click"),
)}


# ------------------------------------------------------------------ the simulated app
class SimFixture:
    """Freefall's simulated FixtureApp as Nova's hands see it: an element table (what axtable.elements
    returns), a find bar and a scroll offset. Commands change it like the real app would.
    busy: a ticker label that changes every busy_ms (Nova reads apps as text, so the busy part is
    a live text element, where Freefall's was a banner of pixels)."""

    def __init__(self, busy: bool = False, busy_ms: float = 250, clock=time.monotonic):
        self.query, self.result = "", "No search yet"
        self.focused, self.find_open, self.scrolled = False, False, 0
        self.busy, self.busy_ms, self.clock = busy, busy_ms, clock
        self.t0 = clock()
        self.log: list[str] = []

    def tick(self) -> int:
        return int((self.clock() - self.t0) * 1000 // self.busy_ms) if self.busy else 0

    def elements(self) -> list[dict]:
        els = [dict(id="e1", role="AXTextField", title="Search", frame=dict(FIELD), **({"value": self.query} if self.query else {})),
               dict(id="e2", role="AXButton", title="Search", frame=dict(BUTTON)),
               dict(id="e3", role="AXStaticText", title=self.result, frame=dict(LABEL))]
        if self.busy:
            els.append(dict(id="e4", role="AXStaticText", title=f"LIVE {self.tick()}", frame=dict(TICKER)))
        return els

    def view(self) -> str:
        """The text the model is given (axtable.format_ax, Nova's own formatter)."""
        from novakit.hands import axtable
        focused = {"role": "AXTextField", "title": "Search"} if self.focused else None
        return axtable.format_ax({"name": "FixtureSim", "window_title": "Fixture"}, self.elements(), focused)

    def search(self):
        self.result = f"Results for {self.query}" if self.query else "Type something first"

    def click_id(self, i: str) -> bool:
        if i == "e1":
            self.focused = True
        elif i == "e2":
            self.focused = False
            self.search()
        else:
            return i in ("e3", "e4")
        self.log.append(f"click {i}")
        return True

    def type(self, text: str, submit: bool = False, into: str | None = None) -> bool:
        if into == "e1":
            self.focused = True
        if not self.focused:
            return True               # typed with no field focused: the keys go nowhere
        self.query += text
        if submit:
            self.search()
        self.log.append(f"type {text!r}")
        return True

    def key(self, combo: str) -> bool:
        combo = combo.lower().replace(" ", "")
        if combo in ("cmd+f", "ctrl+f"):
            self.find_open = True
        elif combo in ("return", "enter") and self.focused:
            self.search()
        self.log.append(f"key {combo}")
        return True

    def scroll(self, direction: str = "down", amount: int = 3) -> bool:
        self.scrolled += 1
        self.log.append(f"scroll {direction} {amount}")
        return True

    def step(self, s: dict) -> bool:
        do = s.get("do")
        if do == "click":
            return self.click_id(str(s.get("id")))
        if do == "type":
            return self.type(str(s.get("text") or ""), bool(s.get("submit")), into=s.get("id"))
        if do == "key":
            return self.key(str(s.get("keys") or ""))
        if do == "scroll":
            return self.scroll(str(s.get("direction") or "down"))
        return False

    def element(self, i: str) -> dict | None:
        return next((e for e in self.elements() if e["id"] == i), None)


def expected(sc: Scenario, fx: SimFixture, said: list[str]) -> bool:
    return {"search": fx.result == "Results for Jev",
            "answer": any("No search yet" in s for s in said),
            "scroll": fx.scrolled > 0,
            "find": fx.find_open,
            "click": fx.result != "No search yet"}[sc.expect]


@contextmanager
def sim_hands(fx: SimFixture):
    """Point Nova's real FastHands.click_name decision at the simulated app (this process only)."""
    from novakit.hands import apps, ax, axmatch, axread, axtable, fasthands
    saved = (apps.front_app, ax.enable_web_ax, axread.focused_element, axtable.find, axtable.lookup,
             fasthands.FastHands.click_id)

    def find(query, pid, limit=8):
        seen, out = set(), []
        for c in axmatch.rank(query, fx.elements(), limit=limit * 2):
            if c["id"] not in seen:
                seen.add(c["id"])
                out.append(c)
        return out[:limit]

    apps.front_app = lambda: {"name": "FixtureSim", "pid": SIM_PID, "bundle_id": "", "window_title": "Fixture"}
    ax.enable_web_ax = lambda pid: True
    axread.focused_element = lambda pid=None: {}
    axtable.find = find
    axtable.lookup = lambda i: None
    fasthands.FastHands.click_id = lambda self, i, label=None: "pressed" if fx.click_id(i) else ""
    try:
        yield
    finally:
        (apps.front_app, ax.enable_web_ax, axread.focused_element, axtable.find, axtable.lookup,
         fasthands.FastHands.click_id) = saved


# ------------------------------------------------------------------ audio
# The spoken requests: each scenario's own words, plus two for the end-of-speech replay. System voice audio has
# no clear licence to ship, so the WAVs are made here with macOS `say` (never played) and kept out of git.
EXTRA_TEXTS = {"pause": "Open the find bar. [[slnc 700]] Then scroll down.",
               "trailing": "Scroll down. [[slnc 800]] Thanks."}


def say_to_wav(text: str, path: Path) -> None:
    if not shutil.which("say") or not shutil.which("afconvert"):
        raise SystemExit("This bench makes its spoken requests with macOS `say` and `afconvert`; neither was found.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        aiff = Path(d) / "request.aiff"
        subprocess.run(["say", "-o", str(aiff), text], check=True, timeout=60)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(aiff), str(path)],
                       check=True, timeout=60)


def cough_pcm(seed: int = 7) -> np.ndarray:
    """A synthetic cough: 0.35 s of noise with a sharp start and a fast decay (seeded, so always the same)."""
    rng = np.random.default_rng(seed)
    n = int(RATE * 0.35)
    t = np.arange(n) / RATE
    burst = rng.normal(0.0, 1.0, n) * np.exp(-t / 0.07) * np.minimum(1.0, t / 0.01)
    burst = np.convolve(burst, np.ones(4) / 4, mode="same")          # a little duller than white noise
    return (burst / np.max(np.abs(burst)) * 12000).astype(np.int16)


def ensure_fixtures() -> None:
    """Make any missing request WAV in bench/fixtures/voice."""
    texts = {**{name: sc.transcript for name, sc in SCENARIOS.items()}, **EXTRA_TEXTS}
    for name, text in texts.items():
        if not (FIX / f"{name}.wav").exists():
            say_to_wav(text, FIX / f"{name}.wav")
    cough = FIX / "cough.wav"
    if not cough.exists():
        FIX.mkdir(parents=True, exist_ok=True)
        with wave.open(str(cough), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(cough_pcm().tobytes())


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1 or w.getframerate() != RATE:
            raise ValueError(f"{path.name}: need 16-bit mono {RATE} Hz")
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.int32)


def last_voiced_s(pcm: np.ndarray, threshold_db: float = -40.0) -> float:
    """End of the last voiced 20 ms frame (Freefall's definition of the end of speech)."""
    step = RATE // 50
    end = 0.0
    for i in range(0, len(pcm), step):
        seg = pcm[i:i + step].astype(np.float64)
        rms = float(np.sqrt(np.mean(seg ** 2))) / 32768 if len(seg) else 0.0
        if rms > 0 and 20 * np.log10(rms) > threshold_db:
            end = min(len(pcm), i + step) / RATE
    return end


def noise(n: int, rng: random.Random, level: int = 30) -> np.ndarray:
    """Quiet room noise (about -60 dBFS), seeded (Freefall's)."""
    return np.array([int(rng.gauss(0, level)) for _ in range(n)], dtype=np.int32)


def fan(n: int, rng: random.Random, level: float = 600.0) -> np.ndarray:
    """Steady low-passed noise, about -35 dBFS: a fan or hum close to the mic (Freefall's)."""
    out = np.empty(n, dtype=np.int32)
    lp = 0.0
    for i in range(n):
        lp = 0.9 * lp + 0.1 * rng.gauss(0, 1)
        out[i] = max(-32768, min(32767, int(lp * level * 4.4)))
    return out


def to_frames(pcm: np.ndarray) -> list[np.ndarray]:
    pcm = np.clip(pcm, -32768, 32767).astype(np.float32) / 32768.0
    pad = (-len(pcm)) % FRAME
    if pad:
        pcm = np.concatenate([pcm, np.zeros(pad, dtype=np.float32)])
    return [pcm[i:i + FRAME].copy() for i in range(0, len(pcm), FRAME)]


# ------------------------------------------------------------------ Nova's Listener on a fed microphone
class StopFeed(Exception):
    pass


class FeedMic:
    """Nova's AudioIO.mic for the Listener: one frame at a time. `ready` is released each time the
    Listener asks for a frame, so the feeder knows the previous frame was fully handled."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.ready = threading.Semaphore(0)

    def get(self, timeout=None):
        self.ready.release()
        f = self.q.get()
        if f is None:
            raise StopFeed
        return f

    def empty(self):
        return self.q.empty()

    def get_nowait(self):
        return self.q.get_nowait()


class FedAudio:
    def __init__(self):
        self.mic = FeedMic()
        self.speaking = False

    def drain_mic(self):
        pass


def _quiet_hook(a, _next=threading.excepthook):
    if a.exc_type is not StopFeed:          # a fed Listener ends by StopFeed: not an error
        _next(a)


def make_listener(rng: random.Random, silence_s: float):
    """A fresh Listener, calibrated on 30 frames of room noise like at Nova's start."""
    if threading.excepthook is not _quiet_hook:
        threading.excepthook = _quiet_hook
    audio = FedAudio()
    for f in to_frames(noise(30 * FRAME, rng)):
        audio.mic.q.put(f)
    events: queue.Queue = queue.Queue()
    saved, nova_listener.log = nova_listener.log, (lambda *a, **k: None)
    try:
        lis = nova_listener.Listener(audio, events, nova_overlay_state.NullOverlay(), silence_s)
    finally:
        nova_listener.log = saved
    audio.mic.ready = threading.Semaphore(0)
    return lis, audio, events


# ------------------------------------------------------------------ stand-ins
class StandInSTT:
    """Stand-in speech to text: the scenario's transcript after a fixed delay. One utterance at a
    time, like Nova's _ears_lock."""

    def __init__(self, text: str, delay_s: float):
        self.text, self.delay_s = text, delay_s
        self.lock = threading.Lock()
        self.calls = 0

    def transcribe(self, audio) -> str:
        with self.lock:
            self.calls += 1
            time.sleep(self.delay_s)
            return self.text


class ParakeetSTT:
    """Nova's own local speech model (novakit.voice.listen.ears.Ears, Parakeet on this Mac). Loaded once."""
    _ears = None

    def __init__(self):
        if ParakeetSTT._ears is None:
            from novakit.voice.listen.ears import Ears
            ParakeetSTT._ears = Ears()
        self.lock = threading.Lock()
        self.calls = 0

    def transcribe(self, audio) -> str:
        with self.lock:
            self.calls += 1
            return ParakeetSTT._ears.transcribe(audio)


def live_ttft_s(text: str, model: str) -> float | None:
    """One real streaming model call: seconds to the first text. None when no key exists."""
    try:
        from novakit.core.paths import KEY_DIR
        keys = [p for p in KEY_DIR.glob("*") if p.is_file() and p.read_text().strip().startswith("sk-ant-")]
    except Exception:
        keys = []
    if not keys and not os.environ.get("ANTHROPIC_API_KEY"):
        print("--live-model: no API key file, so no live call was made", flush=True)
        return None
    from novakit.brain.keyring import KeyRing
    client = KeyRing(None).entries[0][1]
    t = time.perf_counter()
    with client.messages.stream(model=model, max_tokens=40,
                                messages=[{"role": "user", "content": text + " Answer in one short sentence."}]) as s:
        for _ in s.text_stream:
            return time.perf_counter() - t
    return time.perf_counter() - t


# ------------------------------------------------------------------ one run
def one_run(sc: Scenario, pcm: np.ndarray, speech_end_s: float, args, rng: random.Random, stt,
            ttft_override_s: float | None = None) -> dict:
    from novakit.safety import rules as safety
    from novakit.hands.fasthands import FastHands

    jitter = lambda: rng.uniform(1 - args.jitter, 1 + args.jitter)  # noqa: E731
    fx = SimFixture(busy=args.busy_screen, busy_ms=args.busy_ms)
    lis, audio, events = make_listener(rng, args.silence)
    lis.early = stt.transcribe
    pre: dict = {}

    def speech_start():                       # Nova reads the screen while the user is still talking
        def read():
            time.sleep(args.ax_ms / 1000)
            pre["view"] = fx.view()
        pre["thread"] = threading.Thread(target=read, daemon=True)
        pre["thread"].start()

    lis.on_speech_start = speech_start
    threading.Thread(target=lis.run, daemon=True).start()

    heard = pcm + noise(len(pcm), rng)
    tail = noise(int(RATE * args.tail_s), rng)
    frames = to_frames(np.concatenate([heard, tail]))
    marks: dict[str, float] = {}
    notes: list[str] = []
    cut = 0
    ev = None
    fast_until = speech_end_s - 0.5
    anchor = None                                 # (wall, stream seconds) where real time starts
    release_s = None
    if args.endpoint.startswith("release:"):      # push to talk: keys down now, up MS after the end of speech
        release_s = speech_end_s + float(args.endpoint.split(":", 1)[1]) / 1000
        lis.ptt_down()
    for k, f in enumerate(frames):
        start_s, end_s = k * FRAME / RATE, (k + 1) * FRAME / RATE
        audio.mic.ready.acquire()                 # the previous frame is fully handled
        if release_s is not None and start_s >= release_s:
            lis.ptt_up()
            release_s = None
        while not events.empty():
            got = events.get()
            if k * FRAME / RATE >= speech_end_s:
                ev = got
                break
            cut += 1                              # ended inside the request: the rest becomes a new one
        if ev is not None:
            break
        if end_s > fast_until:
            if anchor is None:
                anchor = (time.monotonic(), start_s)
                marks["speech_end"] = anchor[0] + (speech_end_s - start_s)
            time.sleep(max(0.0, anchor[0] + (end_s - anchor[1]) - time.monotonic()))
        audio.mic.q.put(f)
    else:
        audio.mic.ready.acquire()
        if not events.empty():
            ev = events.get()
    audio.mic.q.put(None)
    if ev is None:
        return {"ok": False, "state": "no_end", "cut_off": cut, "notes": ["the Listener never ended the request"],
                **{k: None for _, k in benchlib.COLUMNS}, "model_turns": 0, "frames_to_model": 0}

    def mark(key):
        marks.setdefault(key, time.monotonic())

    mark("endpoint")
    _, utter, during_speech, spec = ev
    ctx_done = threading.Event()
    threading.Thread(target=lambda: (time.sleep(args.ax_ms / 1000), ctx_done.set()), daemon=True).start()
    text = None
    if spec is not None and spec["done"].wait(SPEC_WAIT_S) and spec["text"] is not None:
        text = spec["text"]
        notes.append("early transcript used")
    if text is None:
        text = stt.transcribe(utter)
    mark("transcript")
    text = args.hearing.apply(text)
    rest = nova_wake.wake_match(text)
    query = rest.strip() if rest is not None else text   # in the follow-up window: no name needed
    said: list[str] = []
    turns = 0
    frames_to_model = 0
    views: list[str] = []
    route = "model"
    if route == "model":
        ctx_done.wait()
        if pre.get("thread"):
            pre["thread"].join(1.0)
        views.append(pre.get("view") or fx.view())
        mark("feedback")                           # the overlay shows "thinking"
        for i, turn in enumerate(sc.turns):
            delay = ttft_override_s if (i == 0 and ttft_override_s is not None) else args.ttft_ms * jitter() / 1000
            time.sleep(delay)
            turns += 1
            for kind, body in turn:
                time.sleep(0.01)                    # one streamed chunk
                if kind == "say":
                    said.append(body)
                    mark("answer")
                elif kind == "look":
                    frames_to_model += 1
                elif kind == "see":
                    time.sleep(args.ax_ms / 1000)
                    views.append(fx.view())
                elif kind == "act":
                    for s in body:
                        el = fx.element(str(s.get("id") or ""))
                        name = {"click": "left_click", "type": "type", "key": "key"}.get(s.get("do"), s.get("do"))
                        verdict = safety.check_action(name, {"text": str(s.get("text") or s.get("keys") or "")},
                                                      {"front_app": "FixtureSim", "target": el, "focused": None})
                        if verdict.get("verdict") != "allow":
                            notes.append(f"safety said {verdict.get('verdict')} for {s}: {verdict.get('reason')}")
                            break
                        time.sleep(args.exec_ms / 1000)
                        if fx.step(s):
                            mark("action")
                    FastHands.settle(None)          # Nova lets the app update, then reads it again
                    time.sleep(args.ax_ms / 1000)
                    views.append(fx.view())
        mark("done")
    end = marks.get("speech_end")

    def since(key):
        return None if end is None or key not in marks else round((marks[key] - end) * 1000)

    ok = expected(sc, fx, said) and "done" in marks
    return {"ok": bool(ok), "route": route, "query": query, "cut_off": cut,
            "endpoint_ms": since("endpoint"), "transcript_ms": since("transcript"), "feedback_ms": since("feedback"),
            "action_ms": since("action"), "answer_ms": since("answer"), "done_ms": since("done"),
            "model_turns": turns, "frames_to_model": frames_to_model,
            "view_changes": sum(1 for a, b in zip(views, views[1:]) if a != b), "views": len(views),
            "view_chars": sum(len(v) for v in views), "acted": fx.log, "notes": notes}


def run_speed(args) -> dict:
    out: dict = {}
    rng = random.Random(args.seed)
    names = [args.scenario] if args.scenario != "all" else list(SCENARIOS)
    ensure_fixtures()
    parakeet = ParakeetSTT() if args.stt == "parakeet" else None
    live_used = False
    for name in names:
        sc = SCENARIOS[name]
        pcm = read_wav(FIX / f"{name}.wav")
        speech_end_s = last_voiced_s(pcm)
        runs = []
        for i in range(1, args.runs + 1):
            stt = parakeet or StandInSTT(sc.transcript, args.stt_ms * rng.uniform(1 - args.jitter, 1 + args.jitter) / 1000)
            override = None
            if args.live_model and not live_used and name == "answer":
                live_used = True
                override = live_ttft_s(sc.transcript, args.live_model_id)
            r = one_run(sc, pcm, speech_end_s, args, rng, stt, override)
            if override is not None:
                r["notes"].append(f"live model call: first token after {override * 1000:.0f} ms")
            r["run"] = i
            runs.append(r)
            print(f"{name} {i}: {'ok' if r['ok'] else 'FAIL'} route={r.get('route')} endpoint={r['endpoint_ms']} "
                  f"transcript={r['transcript_ms']} feedback={r['feedback_ms']} action={r['action_ms']} "
                  f"answer={r['answer_ms']} done={r['done_ms']} turns={r['model_turns']}"
                  + (f" cut={r['cut_off']}" if r.get("cut_off") else ""), flush=True)
        out[name] = runs
    return out


# ------------------------------------------------------------------ end of speech only
def replay_cases() -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """name -> (what the mic hears, the speech alone): every bench request, plus "Scroll down"
    followed by a fan and by a cough (Freefall's replay_cases)."""
    ensure_fixtures()
    cases = {p.stem: (read_wav(p),) * 2 for p in sorted(FIX.glob("*.wav")) if p.stem != "cough"}
    scroll = read_wav(FIX / "scroll.wav")
    gap = np.zeros(int(RATE * 0.3), dtype=np.int32)
    cases["scroll+cough"] = (np.concatenate([scroll, gap, read_wav(FIX / "cough.wav")]), scroll)
    cases["scroll+fan"] = (scroll, scroll)       # the fan is added per run, after the speech
    return cases


def replay(args) -> dict:
    """Feed each case through Nova's Listener frame by frame (no real time, no main loop) with
    seeded room noise and a tail. Records when it ended relative to the last voiced sample of the
    speech, and whether it ended before that (a cut-off: the rest is taken as a new request)."""
    rng = random.Random(args.seed)
    out: dict = {}
    for name, (heard, speech) in replay_cases().items():
        speech_end = last_voiced_s(speech)
        runs = []
        for _ in range(args.runs):
            pcm = heard + noise(len(heard), rng)
            n_tail = int(RATE * args.tail_s)
            tail = fan(n_tail, rng) if name == "scroll+fan" else noise(n_tail, rng)
            frames = to_frames(np.concatenate([pcm, tail]))
            lis, audio, events = make_listener(rng, args.silence)
            threading.Thread(target=lis.run, daemon=True).start()
            end_s = None
            for k, f in enumerate(frames):
                audio.mic.ready.acquire()
                if not events.empty():
                    end_s = k * FRAME / RATE
                    break
                audio.mic.q.put(f)
            else:
                audio.mic.ready.acquire()
                if not events.empty():
                    end_s = len(frames) * FRAME / RATE
            audio.mic.q.put(None)
            runs.append({"endpoint_ms": None if end_s is None else round((end_s - speech_end) * 1000),
                         "cut_off": end_s is not None and end_s < speech_end, "no_end": end_s is None})
        out[name] = runs
        print(f"{name}: " + ", ".join(str(r["endpoint_ms"]) for r in runs[:5]) + (" ..." if len(runs) > 5 else ""),
              flush=True)
    return out


# ------------------------------------------------------------------ main
def parse(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--scenario", choices=["all", *SCENARIOS], default="all")
    ap.add_argument("--label", default="")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--silence", type=float, default=0.5, help="Nova's --silence (seconds of quiet that end a request)")
    ap.add_argument("--endpoint", default="vad",
                    help="vad (Nova's end of speech, hands-free) or release:MS (push to talk: keys up MS after)")
    ap.add_argument("--stt", choices=["stand-in", "parakeet"], default="stand-in",
                    help="stand-in: the transcript after --stt-ms; parakeet: Nova's local speech model")
    ap.add_argument("--stt-ms", type=float, default=300, help="stand-in speech-to-text time for one request")
    ap.add_argument("--ttft-ms", type=float, default=1200, help="stand-in model time to first token, per turn")
    ap.add_argument("--jitter", type=float, default=0.15, help="+/- fraction applied to the stt and model times")
    ap.add_argument("--exec-ms", type=float, default=20, help="simulated client execution per command")
    ap.add_argument("--ax-ms", type=float, default=100, help="simulated Accessibility read of the app")
    ap.add_argument("--tail-s", type=float, default=3.0, help="room noise after the speech")
    ap.add_argument("--busy-screen", action="store_true", help="a ticker in the app changes every --busy-ms")
    ap.add_argument("--busy-ms", type=float, default=250)
    ap.add_argument("--replay", action="store_true", help="end of speech only: every recording plus a fan and a cough")
    ap.add_argument("--live-model", action="store_true",
                    help="one real model call (answer scenario, first run) if an API key exists; off by default")
    ap.add_argument("--live-model-id", default="", help="the model id for --live-model (required with it)")
    ap.add_argument("--json", help="also write the raw results here")
    ap.add_argument("--save-baseline", metavar="NAME", help="write bench/baselines/NAME.json")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse(argv)
    if args.endpoint != "vad" and not re.fullmatch(r"release:\d+(\.\d+)?", args.endpoint):
        print("--endpoint is vad or release:MS")
        return 2
    if args.live_model and not args.live_model_id:
        print("--live-model needs --live-model-id (the model to time)")
        return 2
    block_real_input()
    kind = "replay" if args.replay else ("busy" if args.busy_screen else "speed")
    label = args.label or kind
    saved = {k: v for k, v in vars(args).items() if k not in ("json", "save_baseline")}
    if args.replay:
        results = replay(args)
        summary = benchlib.replay_summary(results)
        head = (f"\n{label}: end of speech, {args.runs} runs per audio, seed {args.seed}, Nova silence "
                f"{args.silence:g} s\nmachine: {benchlib.machine()}\ndate: {time.strftime('%Y-%m-%d')}\n"
                "ms from the last voiced 20 ms of the speech")
        table = benchlib.replay_table(results, args.tail_s)
    else:
        with tempfile.TemporaryDirectory() as d:
            from novakit.voice.listen.hearing import Hearing
            args.hearing = Hearing(Path(d) / "hearing.json")   # the seed corrections, never the user's file
            results = run_speed(args)
            del args.hearing
        summary = benchlib.speed_summary(results)
        head = (f"\n{label}: {args.runs} runs per scenario, seed {args.seed}, endpoint {args.endpoint}, "
                f"Nova silence {args.silence:g} s, "
                + ("speech to text Parakeet (local), " if args.stt == "parakeet" else f"stt {args.stt_ms:.0f} ms, ")
                + f"model {args.ttft_ms:.0f} ms to first token, "
                + (f"busy app every {args.busy_ms:.0f} ms, " if args.busy_screen else "")
                + f"jitter {args.jitter:.2f}\nmachine: {benchlib.machine()}\ndate: {time.strftime('%Y-%m-%d')}\n"
                "ms from the end of speech")
        table = benchlib.speed_table(results)
        if args.busy_screen:
            table += "\n\nViews of the app the model read, and how many differed from the one before (the ticker):\n" + \
                "\n".join(f"- {n}: {sum(r.get('views', 0) for r in rs) / max(1, len(rs)):.1f} views, "
                          f"{summary[n].get('view_changes', 0):.1f} changed, frames to model "
                          f"{summary[n]['frames_to_model']:.1f}" for n, rs in results.items())
    doc = benchlib.record(kind, saved, results, summary)
    raw = benchlib.save(doc, benchlib.RESULTS / f"{kind}-result-{label}.json")
    if args.json:
        benchlib.save(doc, Path(args.json))
    if args.save_baseline:
        p = benchlib.save(doc, benchlib.BASELINES / f"{args.save_baseline}.json")
        print(f"baseline saved: {p}")
    print(head)
    print(table)
    print(f"raw results: {raw}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
