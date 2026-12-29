"""Hearing, push to talk, the keyboard confirm, speech models and the voice. Synthetic audio only: no microphone,
no speakers, no real key presses."""
import hashlib
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from novakit.voice.listen import audio_io
from novakit.voice.listen import hotkeys as hk
from novakit.voice.listen import hotkeys_conflicts as HKconflicts
from novakit.voice.listen import hotkeys_shortcut as HKshortcut
from novakit.voice.listen import listener as nova_listener
from novakit.ui import overlay_state as nova_overlay_state
from novakit.app import runtime as nova_runtime
from novakit import settings as settings_mod
from novakit.safety import approvals as safety_approvals
from novakit.voice.listen import engines as se
from novakit.voice.listen import engines_backends as ENGbackends
from novakit.voice.listen import engines_base as ENGbase
from novakit.voice.listen import engines_models as ENGmodels
from novakit.voice.listen import utterance
from novakit.voice.speak import voice_out


def test_noise_is_not_speech():
    assert utterance.clean_transcript("(coughing) (music) ♪ ♪") == ""
    assert utterance.clean_transcript("[ Silence ] open *laughs* Slack") == "open Slack"
    assert not utterance.heard_speech(np.full(16000, 0.0005, np.float32))


def start(levels):
    audio = SimpleNamespace(mic=queue.Queue(), speaking=False, drain_mic=lambda: None)
    for lv in [0.001] * 30 + levels:
        audio.mic.put(np.full(nova_listener.FRAME, lv, dtype=np.float32))
    ev, calls = queue.Queue(), []
    lis = nova_listener.Listener(audio, ev, nova_overlay_state.NullOverlay(), 0.4)
    lis.early = lambda a: (calls.append(len(a)), "early")[1]
    threading.Thread(target=lis.run, daemon=True).start()
    return lis, ev, audio, calls


def test_a_steady_hum_ends_the_utterance():
    lis, ev, _, _ = start([0.1] * 20 + [0.02] * 120)
    assert len(ev.get(timeout=5)[1]) < 60 * nova_listener.FRAME
    time.sleep(0.5)
    assert ev.empty()                                   # the hum alone opens nothing


def test_a_soft_last_word_is_not_lost():
    sil = int(0.4 * nova_listener.MIC_RATE / nova_listener.FRAME)
    _, ev, _, calls = start([0.1] * 20 + [0.0005] * (sil // 2 + 1) + [0.004] * 6 + [0.0005] * (sil + 4))
    _, audio, _, spec = ev.get(timeout=5)
    assert len(calls) == 1 and spec["text"] is None and abs(float(audio[-1]) - 0.004) < 1e-6


def test_push_to_talk_hears_soft_speech_and_drops_silence():
    lis, ev, audio, _ = start([])
    for level in (0.0, 0.004):
        lis.ptt_down()
        for _ in range(15):
            audio.mic.put(np.full(nova_listener.FRAME, level, np.float32))
        time.sleep(0.3)
        lis.ptt_up()
        for _ in range(5):
            audio.mic.put(np.full(nova_listener.FRAME, level, np.float32))
        time.sleep(0.4)
        if level == 0.0:
            assert ev.empty()
    _, a, _, spec = ev.get(timeout=5)
    assert spec["ptt"] and len(a) >= 15 * nova_listener.FRAME


class Keys:
    def __init__(self):
        self.down, self.flags = set(), 0

    def state(self, code):
        return code in self.down


def test_talk_key_fires_once_and_releases_with_the_key():
    k, ev = Keys(), []
    m = hk.KeyMonitor(k.state, lambda: k.flags)
    m.bind("talk", HKconflicts.FALLBACK_TALK, lambda: ev.append("down"), lambda: ev.append("up"))
    k.flags = HKshortcut.FLAG_BITS["control"] | HKshortcut.FLAG_BITS["shift"]
    k.down.add(HKshortcut.SPACE)
    m.tick()
    m.tick()
    k.flags = 0
    m.tick()
    assert ev == ["down"]
    k.down.clear()
    m.tick()
    assert ev == ["down", "up"]


def test_return_answers_only_a_pending_approval_and_never_in_a_text_field():
    k, answers, token = Keys(), [], {"t": None}
    m = hk.KeyMonitor(k.state, lambda: k.flags)
    c = hk.ConfirmKeys(ttl=60)
    c.on_answer, c.return_free, c.pending = answers.append, (lambda: True), (lambda: token["t"])
    c.attach(m)

    def press(code):
        k.down.add(code)
        m.tick()
        k.down.discard(code)
        m.tick()
    press(hk.RETURN)
    assert answers == []
    token["t"] = ("approval", 1)
    press(hk.RETURN)
    press(hk.RETURN)
    assert answers == [True]
    token["t"] = ("approval", 2)
    c.return_free = lambda: False
    press(hk.RETURN)
    press(hk.ESCAPE)
    assert answers == [True, False]


def test_a_speech_server_must_be_on_this_mac():
    assert ENGbackends.loopback_url("http://127.0.0.1:8178/v1/") == "http://127.0.0.1:8178/v1"
    for bad in ("http://10.1.1.1/v1", "http://u:p@127.0.0.1/v1"):
        with pytest.raises(se.SpeechError):
            ENGbackends.loopback_url(bad)


def test_a_model_file_with_the_wrong_hash_is_never_installed(monkeypatch, tmp_path):
    good = b"hello model"
    m = ENGmodels.LocalModel("tiny", "tiny", "x/tiny", "rev", {"a.bin": ("a.bin", len(good), hashlib.sha256(good).hexdigest())},
                      "mlx")
    monkeypatch.setitem(ENGmodels.MODELS, "tiny", m)
    monkeypatch.setattr(ENGbase, "MODELS_DIR", tmp_path)
    ENGmodels.install("tiny", opener=lambda u: iter([good[:5], good[5:]]), copies=[])
    assert (tmp_path / "tiny" / "a.bin").read_bytes() == good
    (tmp_path / "tiny" / "a.bin").unlink()
    with pytest.raises(se.SpeechError):
        ENGmodels.install("tiny", opener=lambda u: iter([b"hello modeX"]), copies=[])
    assert not list((tmp_path / "tiny").iterdir())


@pytest.mark.parametrize("rate", [0.8, 1.25])
def test_voice_speed_keeps_the_pitch(rate):
    sr = 48000
    x = (0.3 * np.sin(2 * np.pi * 220 * np.arange(sr * 2) / sr)).astype(np.float32)
    y = np.concatenate(list(voice_out.stretch_stream([x[i:i + 15360] for i in range(0, len(x), 15360)], rate)))
    assert abs(len(y) / sr - 2 / rate) < 0.06
    assert abs(np.sum(np.diff(np.sign(y[4800:-4800])) != 0) / (len(y) - 9600) * sr / 2 - 220) < 5


def test_a_chosen_microphone_that_will_not_open_falls_back(monkeypatch):
    envs = []

    def fake_spawn(self):
        envs.append({"NOVA_MIC": self.mic_choice} if self.mic_choice and not self._mic_failed else {})
        self.proc = SimpleNamespace(rc=None, poll=lambda: None, kill=lambda: None, returncode=None)
        self.ready = threading.Event()
        self.ready.set()
        self.last_frame = time.time() + 100
    monkeypatch.setattr(audio_io.AudioIO, "_spawn", fake_spawn)
    monkeypatch.setattr(audio_io, "HELPER", Path(__file__))
    a = audio_io.AudioIO(microphone="Moon")
    a.proc = SimpleNamespace(poll=lambda: audio_io.MIC_FAILED, kill=lambda: None, returncode=audio_io.MIC_FAILED)
    t0 = time.time()
    while len(envs) < 2 and time.time() - t0 < 5:
        time.sleep(0.05)
    a._closing = True
    assert envs[:2] == [{"NOVA_MIC": "Moon"}, {}]


class Spoken:
    def __init__(self):
        self.speaking, self.flushed, self.played = False, 0, []

    def flush(self):
        self.flushed += 1

    def play(self, a):
        self.played.append(a)
        return len(self.played)


def bare_nova(tmp_path):
    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    n._speech_settings0 = settings_mod.Settings(tmp_path / "s.json")
    n.brain = SimpleNamespace(settings=n._speech_settings0, hearing=SimpleNamespace(apply=lambda t: t),
                              approvals=None, drop_approval=lambda why="": None)
    n.args = SimpleNamespace(voice="alba")
    n.audio, n.overlay, n.events = Spoken(), nova_overlay_state.NullOverlay(), queue.Queue()
    n.interrupt, n.voiceid, n.busy, n.awake_until = threading.Event(), None, True, 0
    n.listener = SimpleNamespace(ptt_active=False, utt=1)
    n.decider = SimpleNamespace(ask_choice=lambda *a: None, turn=lambda t: None)
    return n


def _halt_order(p_stop):
    from novakit.brain.decide import orders
    p = dict.fromkeys(orders.NAMES, 0.0)
    p["stop"], p["other"] = p_stop, 1.0 - p_stop
    return orders.Order(p)


def test_stop_acts_mid_sentence_only_when_meant_for_nova(tmp_path):
    n = bare_nova(tmp_path)
    n.order = lambda text, during=False: _halt_order(0.95)        # the model on this Mac hears a sure stop
    n._on_partial("stop")
    assert n.interrupt.is_set() and n.audio.flushed == 1
    n = bare_nova(tmp_path)
    n.order = lambda text, during=False: None                     # no model on this Mac: only the fixed word acts
    n._on_partial("wait")
    assert not n.interrupt.is_set()
    n._on_partial("stop")                                         # stop_word.py: no model needed
    assert n.interrupt.is_set()
    n = bare_nova(tmp_path)
    n.order = lambda text, during=False: None
    n._on_partial("how do I stop")                                # a question about stopping is no stop
    assert not n.interrupt.is_set()
    n = bare_nova(tmp_path)
    n.busy = False
    n._on_partial("stop the car over there")
    assert not n.interrupt.is_set() and n.events.empty()


def test_keyboard_keys_are_armed_only_while_an_approval_waits(tmp_path):
    n = bare_nova(tmp_path)
    n._key_answer(True)
    assert n.events.get_nowait()[3]["done"].is_set()
    n.brain.approvals = safety_approvals.Approvals(clock=lambda: 100.0)
    assert n._approval_token() is None
    n.brain.approvals.ask("step:send", "sends the message", 3)
    assert n._approval_token()
    n.brain.approvals.drop()
    assert n._approval_token() is None
