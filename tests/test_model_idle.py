"""Loading late, letting go when idle, and the one priority gate for local runs. Fakes and fake clocks only: no model is
loaded, no Mac state is read."""
import threading
import time

from novakit.core import infer
from novakit.voice.speak import pocket
from tests.test_local_decider import FakeBackend, make


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_gate_serves_speech_before_waiting_background():
    gate, order, started, queued = infer.Gate(), [], threading.Event(), threading.Event()

    def hold():
        with gate.run(infer.BACKGROUND):
            started.set()
            queued.wait(5)                     # let go only once all three wait

    def want(prio, name):
        with gate.run(prio):
            order.append(name)

    t0 = threading.Thread(target=hold)
    t0.start()
    started.wait()
    waiters = []
    for n, (prio, name) in enumerate(((infer.BACKGROUND, "background"), (infer.DECISION, "decision"),
                                      (infer.SPEECH, "speech")), 1):
        t = threading.Thread(target=want, args=(prio, name))
        t.start()
        waiters.append(t)
        deadline = time.monotonic() + 5
        while gate.waiting() < n and time.monotonic() < deadline:   # registered, however slow the machine
            time.sleep(0.001)
    queued.set()
    for t in (t0, *waiters):
        t.join()
    assert order == ["speech", "decision", "background"]


def test_gate_is_reentrant_on_one_thread():
    gate = infer.Gate()
    with gate.run(infer.SPEECH):
        with gate.run(infer.BACKGROUND):
            pass
    assert gate.waiting() == 0


def test_idle_rule():
    assert not infer.idle_long_enough(0, 1000, 0)
    assert not infer.idle_long_enough(900, 1000, 300)
    assert infer.idle_long_enough(600, 1000, 300)


def test_unload_says_one_line_with_memory_freed():
    held, lines = [3 * 1024 ** 3], []
    freed = infer.unload("thing", lambda: held.__setitem__(0, 1024 ** 3), lambda: held[0], lines.append, clock=Clock())
    assert freed == 2 * 1024 ** 3 and len(lines) == 1 and "2.00 GB" in lines[0] and "thing unloaded" in lines[0]


def idle_decider(tmp_path, clock):
    d = make(tmp_path)
    d._now = clock
    d.last_used = clock()
    return d


def test_decider_loads_on_first_use_and_unloads_when_idle(tmp_path):
    FakeBackend.instances.clear()
    clock, lines = Clock(), []
    d = idle_decider(tmp_path, clock)
    d.log = lines.append
    assert d.backend is None and not FakeBackend.instances        # nothing loaded at start
    d.ask_choice("x", {"q": ("question", ["a", "b"])})
    d.wait_idle()
    assert d.backend is not None
    clock.t += 100
    assert not d.release_if_idle(300)                             # not idle long enough
    clock.t += 300
    assert not d.release_if_idle(300, busy=lambda: True)          # a call, the owner talking...
    assert d.release_if_idle(300)
    d.wait_idle()
    assert d.backend is None and d.questions is None and d.status == "idle"
    assert any("unloaded" in line and "freed" in line for line in lines)
    d.ask_choice("x", {"q": ("question", ["a", "b"])})            # and loads again on the next question
    d.wait_idle()
    assert d.backend is not None


def test_decider_never_unloads_with_zero_or_work_queued(tmp_path):
    clock = Clock()
    d = idle_decider(tmp_path, clock)
    d.ask_choice("x", {"q": ("question", ["a", "b"])})
    d.wait_idle()
    clock.t += 10_000
    assert not d.release_if_idle(0)
    d._put(("release", (300, lambda: True)))                      # busy when the worker looks: kept
    d.wait_idle()
    assert d.backend is not None


class FakeNet:
    pass


def test_voice_unloads_when_idle_and_not_busy():
    v, clock = pocket.PocketVoice(), Clock()
    v.net, v.sp, v.primed = FakeNet(), object(), {"alba": 1}
    v.last_used = clock()
    clock.t += 400
    assert not v.release_if_idle(300, busy=lambda: True, now=clock)
    assert not v.release_if_idle(0, now=clock)
    assert v.net is not None
    assert v.release_if_idle(300, now=clock)
    assert v.net is None and v.sp is None and not v.primed


def test_voice_is_not_released_while_a_frame_is_made():
    v, clock = pocket.PocketVoice(), Clock()
    v.net = FakeNet()
    v.last_used = clock()
    clock.t += 400
    with v.lock:
        t = threading.Thread(target=lambda: results.append(v.release_if_idle(300, now=clock)))
        results = []
        t.start()
        t.join()
    assert results == [False] and v.net is not None


def test_the_model_cache_is_capped_for_the_whole_process():
    """MLX's cache grew with every new audio or sentence length when nothing capped it (17.5 GB over 200 clips)."""
    import mlx.core as mx
    infer.limit_cache(12345678)
    assert mx.set_cache_limit(infer.CACHE_BYTES) == 12345678       # set_cache_limit returns the limit it replaces
    assert infer.CACHE_BYTES <= 64 * 1024**2

