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
