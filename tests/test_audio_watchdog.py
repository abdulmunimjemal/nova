"""The audio helper is restarted when the microphone goes silent, and falls back to the plain mic."""
import time
from pathlib import Path

from novakit.voice.listen import audio_io


class FakeProc:
    def __init__(self, rc=None):
        self.rc = rc
        self.returncode = rc

    def poll(self):
        return self.rc

    def kill(self):
        self.rc = -9


def make(monkeypatch):
    spawned = []

    def fake_spawn(self):
        spawned.append(self.echo_cancel)
        self.proc = FakeProc()
        self.ready = audio_io.threading.Event()
        self.ready.set()
        self.last_frame = time.time()
    monkeypatch.setattr(audio_io.AudioIO, "_spawn", fake_spawn)
    monkeypatch.setattr(audio_io, "HELPER", Path(__file__))     # the helper is faked: it need not be built
    monkeypatch.setattr(audio_io, "SILENT_S", 0.3)
    a = audio_io.AudioIO()
    return a, spawned


def test_silent_mic_restarts_then_falls_back(monkeypatch):
    a, spawned = make(monkeypatch)
    statuses = []
    a.on_status = statuses.append
    t0 = time.time()
    while len(spawned) < 3 and time.time() - t0 < 10:
        time.sleep(0.1)
    a._closing = True
    assert spawned[0] is True                 # first start: echo cancellation
    assert False in spawned[2:]               # kept silent: plain microphone
    assert "Reconnecting to the microphone" in statuses


def test_device_change_retries_echo_cancellation(monkeypatch):
    a, spawned = make(monkeypatch)
    a.echo_cancel = False
    n = len(spawned)
    a.last_frame = time.time() + 100          # frames were fine; then the helper exits on a device change
    a.proc = FakeProc(rc=3)
    t0 = time.time()
    while True not in spawned[n:] and time.time() - t0 < 10:
        time.sleep(0.05)
    a._closing = True
    assert True in spawned[n:]


def test_echo_cancellation_comes_back_after_a_bad_moment(monkeypatch):
    """19 Dec: a burst of device changes left Nova on the plain microphone for good, hearing its own voice."""
    monkeypatch.setattr(audio_io, "RETRY_ECHO_S", 0.5)
    a, spawned = make(monkeypatch)
    n = len(spawned)
    a.echo_cancel, a.last_frame = False, time.time() + 100
    t0 = time.time()
    while True not in spawned[n:] and time.time() - t0 < 10:
        time.sleep(0.05)
    a._closing = True
    assert True in spawned[n:]


def test_while_another_app_has_the_microphone_a_closed_one_is_not_a_fault(monkeypatch):
    monkeypatch.setattr(audio_io, "RETRY_ECHO_S", 0.3)
    a, spawned = make(monkeypatch)
    sent = []
    a._send = lambda kind, payload=b"": sent.append(kind)
    a.set_guest(True)
    a.set_guest(True)
    assert spawned == [True, False] and a.closed                 # one switch, without echo cancellation
    time.sleep(1.5)
    assert spawned == [True, False]                              # silent on purpose: not restarted, echo stays off
    a.open_mic(True)
    a.open_mic(True)
    assert sent == [b"O"] and not a.closed
    a.open_mic(False)
    assert sent == [b"O", b"C"] and a.closed
    a.set_guest(False)
    a._closing = True
    assert spawned == [True, False, True] and not a.closed


def test_two_restarts_at_once_leave_one_helper(monkeypatch):
    """The second one found the same broken helper: it was replaced already."""
    a, spawned = make(monkeypatch)
    a._closing = True
    broken = a.proc
    ts = [audio_io.threading.Thread(target=a._restart, kwargs={"seen": broken}) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(spawned) == 2


def test_the_microphone_goes_to_any_app_that_records_and_comes_back():
    from types import SimpleNamespace
    from novakit.voice.listen.mic_turn import BACK_S, MicTurn
    did, now = [], {"app": "", "wanted": False, "beside": False}
    audio = SimpleNamespace(speaking=False, set_guest=lambda on, why="": did.append(("guest", on)),
                            open_mic=lambda on: did.append(("open", on)))
    t = MicTurn(audio, lambda: now["app"], lambda: now["wanted"], lambda: now["beside"], log=lambda *_: None)

    def step(at):
        did.clear()
        t.step(at)
        return dict(did)
    assert step(0) == {"guest": False, "open": True}
    now["app"] = "Some Recorder"
    assert step(1) == {"guest": True, "open": False} and t.app == "Some Recorder"
    now["wanted"] = True                                         # the talk key is held
    assert step(2)["open"]
    now.update(wanted=False, beside=True)                        # speech.when_mic_in_use = listen
    assert step(3) == {"guest": True, "open": True}
    now.update(app="", beside=False)
    assert step(4) == {"guest": True, "open": False}             # a short gap: switching devices
    audio.speaking = True
    assert step(4 + BACK_S)["guest"]                             # not in the middle of a sentence of Nova's
    audio.speaking = False
    assert step(5 + BACK_S) == {"guest": False, "open": True} and not t.app


def test_nova_goes_on_listening_beside_a_recording_it_started():
    from types import SimpleNamespace
    from novakit.voice.listen.mic_turn import BACK_S, MicTurn
    did, now = {}, {"app": "Some Recorder", "mine": True}
    audio = SimpleNamespace(speaking=False, set_guest=lambda on, why="": did.update(guest=on), open_mic=lambda on: did.update(open=on))
    t = MicTurn(audio, lambda: now["app"], lambda: False, lambda: False, log=lambda *_: None, mine=lambda app: now["mine"])
    t.step(0)
    assert did == {"guest": True, "open": True} and t.ours           # as a guest: without call processing
    now["mine"] = False                                               # long ago by now, and still the same recording
    t.step(60)
    assert did["open"] and t.ours
    now["app"] = "Some Dictation"                                     # the user talks to another app meanwhile
    t.step(61)
    assert not did["open"] and not t.ours
    now["app"] = "Some Recorder"
    t.step(62)
    assert did["open"] and t.ours
    now["app"] = ""
    t.step(63)
    t.step(63 + BACK_S)
    assert did == {"guest": False, "open": True} and not t.started


def _call(monkeypatch):
    """The real AudioIO (helper faked) behind the real MicTurn, with another app that records and plays as told."""
    from novakit.voice.listen.mic_turn import MicTurn
    a, spawned = make(monkeypatch)
    a._closing = True                                            # no watchdog: only the turn of the microphone acts
    world = {"records": "", "plays": set()}
    t = MicTurn(a, lambda: world["records"], lambda: False, lambda: False, log=lambda *_: None,
                playing=lambda: set(world["plays"]))
    return a, spawned, world, t


def test_muting_and_unmuting_in_a_call_never_brings_call_processing_back(monkeypatch):
    """A call app can stop recording while the user is muted. Nova took the microphone back then, with Apple's call
    processing, and when the user unmuted, the call's microphone came up beside it and the others heard nothing."""
    from novakit.voice.listen.mic_turn import BACK_S
    a, spawned, world, t = _call(monkeypatch)
    t.step(0)
    assert spawned == [True]                                     # alone: echo cancellation on
    world.update(records="Call App", plays={"Call App"})         # the call starts
    t.step(1)
    for unmute_at in (300, 900):
        world["records"] = ""                                    # muted: the others still play
        for s in range(unmute_at - 298, unmute_at, 2):
            t.step(s)
        assert a.closed                                          # Nova keeps its microphone closed all along
        world["records"] = "Call App"                            # unmuted
        t.step(unmute_at)
    assert spawned == [True, False]                              # one switch away, and never call processing again
    world.update(records="", plays=set())                        # the call ends
    t.step(1000)
    t.step(1000 + BACK_S)
    assert spawned == [True, False, True] and not a.closed


def test_a_dictation_during_a_muted_call_does_not_hand_the_microphone_back(monkeypatch):
    a, spawned, world, t = _call(monkeypatch)
    t.step(0)
    world.update(records="Call App", plays={"Call App"})
    t.step(1)
    world["records"] = ""                                        # muted
    t.step(5)
    world["records"] = "Some Dictation"                          # the user dictates elsewhere meanwhile
    t.step(10)
    world["records"] = ""                                        # done dictating; the call goes on, muted
    for s in range(12, 120, 2):
        t.step(s)
    assert spawned == [True, False] and a.closed


def test_an_app_that_stops_recording_and_plays_nothing_gives_the_microphone_back(monkeypatch):
    from novakit.voice.listen.mic_turn import BACK_S
    a, spawned, world, t = _call(monkeypatch)
    world.update(records="Some Dictation", plays={"Music"})      # another app plays meanwhile: not the one that recorded
    t.step(0)
    world["records"] = ""
    t.step(1)
    t.step(1 + BACK_S)
    assert spawned == [True, False, True] and not a.closed


class QuitProc(FakeProc):
    """A helper that quits when asked (stops its engines first), or one that hangs."""
    def __init__(self, quits=True):
        super().__init__()
        self.quits, self.got, self.killed, self.stdin = quits, b"", False, self

    def write(self, b):
        self.got += b
        if self.quits and b[:1] == b"Q":
            self.rc = self.returncode = 0

    def wait(self, timeout=None):
        if self.rc is None:
            raise audio_io.subprocess.TimeoutExpired("nova_audio", timeout)
        return self.rc

    def kill(self):
        self.rc, self.killed = -9, True


def test_letting_go_of_the_microphone_stops_the_helper_in_order(monkeypatch):
    """Killed, a helper leaves its call processing for Core Audio to undo, just as another app opens the microphone."""
    a, spawned = make(monkeypatch)
    a._closing = True
    old = a.proc = QuitProc()
    a.set_guest(True, why="another app has the microphone")
    assert old.got[:1] == b"Q" and not old.killed and spawned == [True, False]


def test_a_helper_that_does_not_quit_is_killed(monkeypatch):
    monkeypatch.setattr(audio_io, "QUIT_S", 0.05)
    a, spawned = make(monkeypatch)
    a._closing = True
    old = a.proc = QuitProc(quits=False)
    a.set_guest(True)
    assert old.killed and spawned == [True, False]


def test_the_audio_helpers_never_change_system_audio_settings():
    """The default devices, sample rates, exclusive use (hog mode) and volumes belong to the user and to the call. Nova
    only reads them and points its own engines at a microphone, so nothing it does can move a call to another device."""
    root = Path(__file__).resolve().parent.parent
    sources = [*(root / "audio").glob("*.swift"), root / "novakit" / "platform" / "mic_users.py"]
    assert len(sources) >= 3
    for f in sources:
        src = f.read_text()
        assert "AudioObjectSetPropertyData" not in src, f.name
        assert "HogMode" not in src, f.name


# ---- a helper that keeps stopping is not restarted in a storm -------------------------------------------------------
def test_quick_failures_back_off_and_are_told_in_one_summary():
    b = audio_io.RestartBackoff()
    waits, told, now = [], [], 1000.0
    for n in range(40):
        waits.append(b.note(now))
        line = b.line(f"restart {n}", now)
        if line:
            told.append(line)
        now += 2.0                                   # each helper stops at once
    assert waits[0] == 0 and waits[1:5] == [0.5, 1.0, 2.0, 4.0]
    assert max(waits) == audio_io.BACKOFF_CAP_S and b.storm()
    assert told[:3] == ["restart 0", "restart 1", "restart 2"]
    assert len(told) == 4 and "more times" in told[3]      # 40 restarts, 80 seconds: three lines and one count
    assert not any(t.startswith("restart") for t in told[3:])


def test_a_helper_that_ran_a_while_ends_the_streak():
    b = audio_io.RestartBackoff()
    for _ in range(5):
        b.note(10.0)
        b.line("x", 10.0)
    assert b.note(10.0 + audio_io.QUICK_S + 1) == 0 and not b.storm()


def make_idle(monkeypatch, devices):
    a, _ = make(monkeypatch)
    a._closing = True                                # the watchdog of make() stops; this test drives _pause itself
    a._closing = False
    slept = []
    a._devices = lambda: devices[0]
    a._sleep = lambda s: slept.append(s)
    return a, slept


def test_a_storm_waits_long_but_a_new_device_ends_the_wait_at_once(monkeypatch):
    devices = [(("a", True),)]
    a, slept = make_idle(monkeypatch, devices)
    a._backoff.quick = audio_io.STORM_AFTER
    n = {"polls": 0}

    def sleep(s):
        slept.append(s)
        n["polls"] += 1
        if n["polls"] == 3:
            devices[0] = (("a", False), ("b", True))      # a headset is plugged in
    a._sleep = sleep
    assert a._pause(1.0, storm=True) is True
    assert len(slept) == 3 and sum(slept) < audio_io.STORM_WAIT_S and a._backoff.quick == 0
    a._closing = True


def test_a_storm_without_a_device_change_waits_the_long_interval(monkeypatch):
    a, slept = make_idle(monkeypatch, [(("a", True),)])
    a._backoff.quick = audio_io.STORM_AFTER
    assert a._pause(1.0, storm=True) is False
    assert sum(slept) == audio_io.STORM_WAIT_S
    a._closing = True


def test_the_wait_ends_when_another_app_takes_the_microphone(monkeypatch):
    a, slept = make_idle(monkeypatch, [(("a", True),)])
    a._sleep = lambda s: (slept.append(s), setattr(a, "guest", True))
    a._pause(audio_io.STORM_WAIT_S, storm=True)
    assert len(slept) == 1                           # the guest switch restarts the helper itself; no wait goes on
    a._closing = True


class Answer:
    """A start that does or does not report ready, without waiting."""

    def __init__(self, ok):
        self.ok = ok

    def wait(self, timeout=None):
        return self.ok

    def is_set(self):
        return self.ok

    def set(self):
        self.ok = True


class DeadProc(FakeProc):
    def __init__(self):
        super().__init__(rc=134)
        self.stderr = __import__("io").BytesIO(b"player did not see an IO cycle")


def starting(monkeypatch, fails):
    """An AudioIO whose first `fails` helper starts die at once, as after a wake from sleep."""
    starts, waits = [], []

    def fake_spawn(self):
        ok = len(starts) >= fails
        starts.append(ok)
        self.proc = FakeProc() if ok else DeadProc()
        self.ready = Answer(ok)
        self.last_frame = time.time()
    monkeypatch.setattr(audio_io.AudioIO, "_spawn", fake_spawn)
    monkeypatch.setattr(audio_io.AudioIO, "_stop", lambda self, proc: None)
    monkeypatch.setattr(audio_io.AudioIO, "_watchdog", lambda self: None)
    monkeypatch.setattr(audio_io, "HELPER", Path(__file__))
    monkeypatch.setattr(audio_io.time, "sleep", waits.append)
    return starts, waits


def test_a_helper_that_fails_to_start_is_tried_again_with_growing_waits(monkeypatch):
    starts, waits = starting(monkeypatch, fails=3)
    a = audio_io.AudioIO()
    assert starts == [False, False, False, True] and a.ready.is_set()
    assert waits == sorted(waits) and len(waits) == 2 and waits[0] > 0


def test_sound_that_never_starts_still_ends_in_a_clear_error(monkeypatch):
    import pytest
    starts, _ = starting(monkeypatch, fails=99)
    with pytest.raises(RuntimeError, match="did not start"):
        audio_io.AudioIO()
    assert len(starts) == audio_io.START_TRIES + 1          # the first start, then each try


# ---- a helper that is alive but no longer reads ---------------------------------------------------------------------
class HungProc(FakeProc):
    """Its stdin takes nothing until the process is killed, like a full pipe."""
    def __init__(self):
        super().__init__()
        self.stdin, self.gone = self, audio_io.threading.Event()

    def write(self, b):
        self.gone.wait()
        raise BrokenPipeError

    def wait(self, timeout=None):
        if not self.gone.wait(timeout):
            raise audio_io.subprocess.TimeoutExpired("nova_audio", timeout)
        return self.rc

    def kill(self):
        self.rc = self.returncode = -9
        self.gone.set()


def test_a_hung_helper_blocks_nobody_and_is_replaced(monkeypatch):
    import numpy as np
    monkeypatch.setattr(audio_io, "WRITE_S", 0.3, raising=False)
    monkeypatch.setattr(audio_io, "QUIT_S", 0.1)
    a, spawned = make(monkeypatch)
    old = a.proc = HungProc()
    a.last_frame = time.time() + 100                              # frames still arrive: only its stdin is stuck
    done = audio_io.threading.Event()

    def talk():
        for _ in range(20):
            a.play(np.zeros(48000, dtype=np.float32))
        a.flush()
        done.set()
    audio_io.threading.Thread(target=talk, daemon=True).start()
    ok = done.wait(2)
    t0 = time.time()
    while a.proc is old and time.time() - t0 < 5:
        time.sleep(0.05)
    a._closing = True
    old.kill()
    assert ok, "play() waited on a helper that does not read"
    assert a.proc is not old and len(spawned) == 2


def test_the_watchdog_outlives_a_failed_start_and_tries_again(monkeypatch):
    a, spawned = make(monkeypatch)
    good, broken = audio_io.AudioIO._spawn, {"left": 1}

    def spawn(self):
        if broken["left"]:
            broken["left"] -= 1
            raise OSError(35, "Resource temporarily unavailable")
        good(self)
    monkeypatch.setattr(audio_io.AudioIO, "_spawn", spawn)
    a.proc = dead = FakeProc(rc=1)
    t0 = time.time()
    while a.proc is dead and time.time() - t0 < 10:
        time.sleep(0.05)
    a._closing = True
    assert a.proc is not dead and a.proc.poll() is None


def test_a_slow_start_is_waited_for(monkeypatch):
    a, spawned = make(monkeypatch)
    a.ready = audio_io.threading.Event()                          # not ready yet, and no frames
    a.proc = FakeProc()
    a.last_frame = time.time()
    time.sleep(2.0)                                               # well past SILENT_S
    a._closing = True
    assert len(spawned) == 1


def test_a_device_list_that_keeps_changing_does_not_defeat_the_backoff(monkeypatch):
    a, slept = make_idle(monkeypatch, [None])
    looks = []
    a._devices = lambda: (looks.append(1), ("a", len(looks) % 2))[1]
    a._backoff.quick = audio_io.STORM_AFTER
    assert a._pause(1.0, storm=True) is True                     # a real change: one prompt retry
    a._backoff.quick = audio_io.STORM_AFTER
    slept.clear()
    assert a._pause(1.0, storm=True) is False                    # from then on the list may change as it likes
    assert sum(slept) == audio_io.STORM_WAIT_S and a._backoff.storm()
    a._closing = True


def test_the_microphone_queue_never_grows_without_a_listener():
    """Nobody reading (a listener thread that died): the queue keeps the newest frames and never grows past its bound
    (unbounded, it would grow about 230 MB an hour)."""
    import queue
    q = queue.Queue(audio_io.MIC_FRAMES_KEPT)
    for n in range(audio_io.MIC_FRAMES_KEPT * 3):
        audio_io.keep_newest(q, n)
    assert q.qsize() == audio_io.MIC_FRAMES_KEPT and q.get_nowait() == audio_io.MIC_FRAMES_KEPT * 2
