"""Speech, voice and hotkeys ported from Freefall: utterance filtering, end of speech over a hum, the soft last
word, push to talk, partials, shortcuts and their rules, keyboard confirm, speech engines and settings,
voice speed, microphone choice. Synthetic audio only: no microphone, no speakers, no real key presses."""
import http.server
import json
import queue
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from novakit.voice.listen import audio_io
from novakit.voice.listen import hotkeys as hk
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.voice.listen import listener as nova_listener  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402
from novakit.app import runtime as nova_runtime  # noqa: E402
from novakit import settings as settings_mod
from novakit.voice.listen import engines as se
from novakit.settings import speech as speech_settings
from novakit.voice.listen import utterance
from novakit.voice.listen import vad
from novakit.voice.speak import voice_out


# ----------------------------------------------------------------------------- novakit/voice/listen/utterance.py
def test_noise_tags_dropped():
    assert utterance.clean_transcript("[BLANK_AUDIO]") == ""
    assert utterance.clean_transcript("(coughing) (music) ♪ ♪") == ""
    assert utterance.clean_transcript("[ Silence ] open *laughs* Slack") == "open Slack"


def test_heard_speech():
    assert not utterance.heard_speech(np.zeros(16000, np.float32))
    assert not utterance.heard_speech(np.full(16000, 0.0005, np.float32))     # -66 dBFS
    a = np.zeros(16000, np.float32)
    a[8000:8600] = 0.05
    assert utterance.heard_speech(a)


# ----------------------------------------------------------------------------- novakit/voice/listen/vad.py
def test_noise_escape_after_750ms_of_steady_hum():
    e = vad.NoiseEscape(frame_ms=32)
    e.reset(-20)
    for _ in range(5):
        assert not e.feed(-20, True)            # speech
    n = 0
    while not e.feed(-35, True):                # 15 dB under the speech, steady
        n += 1
        assert n < 40
    assert 22 <= n + 1 <= 25                    # 750 ms / 32 ms


def test_noise_escape_not_for_speech_that_moves():
    e = vad.NoiseEscape(frame_ms=32)
    e.reset(-20)
    for i in range(100):
        assert not e.feed(-31 if i % 3 else -42, True)    # quiet but moving by 11 dB


def test_hum_floor_raises_and_decays():
    h = vad.HumFloor()
    assert h.threshold(0.01) == 0.01
    h.raise_to(-34)
    assert h.threshold(0.01) > 0.07             # -22 dBFS
    for _ in range(400):
        h.follow(-70)
    assert h.threshold(0.01) == 0.01


# ----------------------------------------------------------------------------- the Listener
class FakeAudio:
    def __init__(self, frames):
        self.mic = queue.Queue()
        for f in frames:
            self.mic.put(f)
        self.speaking = False

    def drain_mic(self):
        pass


def frames_of(levels):
    return [np.full(nova_listener.FRAME, lv, dtype=np.float32) for lv in levels]


def start(levels, early=True, **attrs):
    calib = [0.001] * 30
    audio = FakeAudio(frames_of(calib + levels) if levels and not isinstance(levels[0], np.ndarray)
                      else frames_of(calib) + levels)
    ev = queue.Queue()
    lis = nova_listener.Listener(audio, ev, nova_overlay_state.NullOverlay(), 0.4)
    calls = []
    if early:
        lis.early = lambda a: (calls.append(len(a)), f"text{len(a)}")[1]
    for k, v in attrs.items():
        setattr(lis, k, v)
    return lis, ev, audio, calls


def test_hum_ends_the_utterance():
    lis, ev, _, _ = start([0.1] * 20 + [0.02] * 60)
    threading.Thread(target=lis.run, daemon=True).start()
    kind, audio, barge, spec = ev.get(timeout=5)
    assert len(audio) < 60 * nova_listener.FRAME         # ended during the hum, not at the 120 s cap
    assert lis.hum.level_db > -40               # the hum is the room now


def test_hum_alone_opens_nothing_after_escape():
    lis, ev, audio, _ = start([0.1] * 20 + [0.02] * 120)
    threading.Thread(target=lis.run, daemon=True).start()
    ev.get(timeout=5)
    time.sleep(0.5)
    assert ev.empty()


def test_soft_last_word_drops_the_early_transcript():
    sil = int(0.4 * nova_listener.MIC_RATE / nova_listener.FRAME)
    # speech, a pause (early run starts), a soft word under the voice threshold, then the end
    lis, ev, _, calls = start([0.1] * 20 + [0.0005] * (sil // 2 + 1) + [0.004] * 6 + [0.0005] * (sil + 4))
    threading.Thread(target=lis.run, daemon=True).start()
    kind, audio, barge, spec = ev.get(timeout=5)
    assert len(calls) == 1                      # an early run started in the pause ...
    assert spec["text"] is None                 # ... and was dropped: the whole recording is transcribed
    assert abs(float(audio[-1]) - 0.004) < 1e-6                     # with the soft word in it


def test_room_quiet_keeps_the_early_transcript():
    sil = int(0.4 * nova_listener.MIC_RATE / nova_listener.FRAME)
    lis, ev, _, calls = start([0.1] * 20 + [0.0012] * (sil + 4))   # room level after the speech
    threading.Thread(target=lis.run, daemon=True).start()
    kind, audio, barge, spec = ev.get(timeout=5)
    assert spec is not None and spec["done"].wait(1) and len(calls) == 1


def test_push_to_talk_without_voice_threshold():
    lis, ev, audio, _ = start([], early=False)
    threading.Thread(target=lis.run, daemon=True).start()
    lis.ptt_down()
    for _ in range(15):
        audio.mic.put(np.full(nova_listener.FRAME, 0.004, np.float32))     # soft speech, under the threshold
    time.sleep(0.3)
    assert lis.in_speech and lis.ptt_active
    lis.ptt_up()
    for _ in range(5):
        audio.mic.put(np.full(nova_listener.FRAME, 0.004, np.float32))
    kind, a, barge, spec = ev.get(timeout=5)
    assert spec["ptt"] and spec["done"].is_set()
    assert len(a) >= 15 * nova_listener.FRAME


def test_push_to_talk_silence_is_dropped():
    lis, ev, audio, _ = start([], early=False)
    threading.Thread(target=lis.run, daemon=True).start()
    lis.ptt_down()
    for _ in range(10):
        audio.mic.put(np.zeros(nova_listener.FRAME, np.float32))
    time.sleep(0.2)
    lis.ptt_up()
    for _ in range(5):
        audio.mic.put(np.zeros(nova_listener.FRAME, np.float32))
    time.sleep(0.4)
    assert ev.empty()


def test_partials_every_second_while_talking():
    got = []
    lis, ev, audio, _ = start([0.1] * 100 + [0.0005] * 20, early=False,
                              partial=lambda a: f"words {len(a)}", on_partial=lambda t, a: got.append(t))
    threading.Thread(target=lis.run, daemon=True).start()
    ev.get(timeout=5)
    time.sleep(0.2)
    assert 2 <= len(got) <= 4                   # about 3.2 s of speech, one per second


# ----------------------------------------------------------------------------- novakit/voice/listen/hotkeys.py
def test_shortcut_parse_and_display():
    s = hk.Shortcut.parse("ctrl+shift+space")
    assert s == hk.FALLBACK_TALK and s.display == "⌃⇧Space" and s.combo == "control+shift+space"
    assert hk.Shortcut.parse("⇧⌘Space") == hk.DEFAULT_OPEN
    assert hk.Shortcut.parse("option+cmd+k").words == "Option, Command and K"
    assert hk.Shortcut.parse("ctrl+shift") is None and hk.Shortcut.parse("ctrl+q+w") is None
    assert hk.Shortcut.from_js("Space", ctrl=True) == hk.OLD_DEFAULT_TALK


def test_conflict_rules():
    assert hk.conflict(hk.Shortcut.parse("escape")).blocking
    assert hk.conflict(hk.Shortcut.parse("shift+k")).blocking               # typing would trigger it
    assert hk.conflict(hk.Shortcut.parse("cmd+space")).blocking             # Spotlight
    c = hk.conflict(hk.Shortcut.parse("control+space"))
    assert c and not c.blocking                                             # input source: warning only
    assert hk.conflict(hk.Shortcut.parse("f5")) is None
    assert hk.conflict(hk.OLD_DEFAULT_TALK, [hk.OLD_DEFAULT_TALK]).blocking  # each needs its own keys
    assert hk.conflict(hk.Shortcut.parse("control+option+n")) is None


SOURCES_TWO = [{"InputSourceKind": "Keyboard Layout"}, {"InputSourceKind": "Keyboard Input Method"},
               {"InputSourceKind": "Non Keyboard Input Method"}]


def test_input_source_clash():
    assert hk.keyboard_sources(SOURCES_TWO) == 2
    assert hk.system_holds(hk.OLD_DEFAULT_TALK, {}, 2)
    assert not hk.system_holds(hk.OLD_DEFAULT_TALK, {}, 1)
    assert not hk.system_holds(hk.DEFAULT_TALK, {}, 2)                       # Right Option: never an input source key
    off = {"60": {"enabled": False}, "61": {"enabled": False}}
    assert not hk.system_holds(hk.OLD_DEFAULT_TALK, off, 2)
    moved = {"60": {"enabled": True, "value": {"parameters": [32, 49, 0x40000 | 0x20000]}}}
    assert hk.system_holds(hk.FALLBACK_TALK, moved, 2)


def old_mac(tmp_path, talk="control+space"):
    """A Mac that saved the old talk default before Right Option (the whole settings file is always saved)."""
    import json
    (tmp_path / "s.json").write_text(json.dumps({"hotkeys": {"talk": talk}}))
    return settings_mod.Settings(tmp_path / "s.json")


def test_talk_moved_once(tmp_path):
    st = old_mac(tmp_path)
    note = hk.migrate_talk_once(st, symbolic={}, sources=2)
    assert "⌃⇧Space" in note
    assert st.get()["hotkeys"]["talk"] == "control+shift+space" and st.get()["hotkeys"]["talk_moved"]
    st.update({"hotkeys.talk": "control+space"})                 # the user picks it on purpose: kept
    assert hk.migrate_talk_once(st, symbolic={}, sources=2) is None
    assert st.get()["hotkeys"]["talk"] == "control+space"


def test_no_move_with_one_keyboard(tmp_path):
    st = old_mac(tmp_path)
    assert hk.migrate_talk_once(st, symbolic={}, sources=1) is None
    assert st.get()["hotkeys"]["talk"] == "control+space"


def test_recorder():
    assert hk.record(js={"code": "Escape"})["cancelled"]
    r = hk.record(js={"code": "KeyK", "ctrlKey": True, "altKey": True}, slot="stop", current={"talk": "control+space"})
    assert r["ok"] and r["value"] == "control+option+k"
    r = hk.record(js={"code": "Space", "ctrlKey": True}, slot="stop", current={"talk": "control+space"})
    assert not r["ok"] and "already a Nova shortcut" in r["message"]


class Keys:
    def __init__(self):
        self.down, self.flags = set(), 0

    def state(self, code):
        return code in self.down


def test_key_monitor_hold_and_release():
    k, ev = Keys(), []
    m = hk.KeyMonitor(k.state, lambda: k.flags)
    m.bind("talk", hk.FALLBACK_TALK, lambda: ev.append("down"), lambda: ev.append("up"))
    k.flags = hk.FLAG_BITS["control"]
    k.down.add(hk.SPACE)
    m.tick()
    assert ev == []                              # Shift missing: not this shortcut
    k.down.clear()
    m.tick()
    k.flags |= hk.FLAG_BITS["shift"]
    k.down.add(hk.SPACE)
    m.tick()
    m.tick()
    assert ev == ["down"]                        # fires once per press
    k.flags = 0                                  # modifiers released first: still held until Space goes up
    m.tick()
    assert ev == ["down"]
    k.down.clear()
    m.tick()
    assert ev == ["down", "up"]


def test_key_monitor_needs_the_key_edge():
    k, ev = Keys(), []
    m = hk.KeyMonitor(k.state, lambda: k.flags)
    m.bind("open", hk.DEFAULT_OPEN, lambda: ev.append("open"))
    k.down.add(hk.SPACE)                         # Space held first, modifiers after: Carbon would not fire
    m.tick()
    k.flags = hk.FLAG_BITS["shift"] | hk.FLAG_BITS["cmd"]
    m.tick()
    assert ev == []


def test_keyboard_confirm():
    k, answers = Keys(), []
    m = hk.KeyMonitor(k.state, lambda: k.flags)
    c = hk.ConfirmKeys(ttl=60)
    c.on_answer = answers.append
    c.return_free = lambda: True
    token = {"t": None}
    c.pending = lambda: token["t"]
    c.attach(m)

    def press(code):
        k.down.add(code)
        m.tick()
        k.down.discard(code)
        m.tick()
    press(hk.RETURN)
    assert answers == []                         # nothing pending: Return belongs to the app
    token["t"] = ("approval", 1)
    press(hk.RETURN)
    assert answers == [True]
    press(hk.RETURN)
    assert answers == [True]                     # answered once
    token["t"] = ("approval", 2)
    c.return_free = lambda: False                # focus is in a text field: Return typed there
    press(hk.RETURN)
    assert answers == [True]
    press(hk.ESCAPE)
    assert answers == [True, False]
    token["t"] = None
    c.arm("send the email")                      # the approval code's hook
    c.return_free = lambda: True
    press(hk.RETURN)
    assert answers == [True, False, True]


def test_keyboard_confirm_expires_and_clears():
    c = hk.ConfirmKeys(ttl=0.2)
    tok = {"t": ("approval", 1)}
    c.pending = lambda: tok["t"]
    assert c.armed()
    tok["t"] = None
    assert not c.armed()                         # answered by voice: Return is the user's again
    tok["t"] = ("approval", 2)
    assert c.armed()
    time.sleep(0.25)
    assert not c.armed()


def test_hotkeys_apply_from_settings(tmp_path):
    st = settings_mod.Settings(tmp_path / "s.json")
    st.update({"hotkeys.stop": "control+option+s"})
    k = Keys()
    m = hk.KeyMonitor(k.state, lambda: k.flags)
    fired = []
    h = hk.Hotkeys(st, lambda: fired.append("talk"), lambda: fired.append("up"), lambda: fired.append("open"),
                   lambda: fired.append("stop"), monitor=m, confirm=hk.ConfirmKeys())
    h.apply()
    assert set(m.bindings) >= {"talk", "open", "stop", "confirm_yes", "confirm_no"}
    k.flags = hk.FLAG_BITS["control"] | hk.FLAG_BITS["option"]
    k.down.add(hk.KEY_CODES["s"])
    m.tick()
    assert fired == ["stop"]
    st.update({"hotkeys.enabled": False})
    h.apply()
    assert "talk" not in m.bindings


# ----------------------------------------------------------------------------- settings
def test_speech_settings_validation(tmp_path):
    st = settings_mod.Settings(tmp_path / "s.json")
    r = st.update({"voice.rate": "faster", "voice.name": "male", "speech.language": "Arabic",
                   "speech.engine": "v3", "speech.microphone": "the default", "speech.act_early": "work"})
    assert r.startswith("Changed")
    s = st.get()
    assert s["voice"]["rate"] == 1.15 and s["voice"]["name"] == "javert"
    assert s["speech"]["language"] == "ar" and s["speech"]["engine"] == "parakeet-v3"
    assert s["speech"]["microphone"] == ""
    assert st.update({"voice.rate": "3"}).startswith("Nothing changed")
    assert st.update({"hotkeys.talk": "cmd+space"}).startswith("Nothing changed")
    assert st.update({"hotkeys.talk": ""}).startswith("Nothing changed")
    assert st.update({"speech.server_url": "http://10.0.0.5:8178/v1"}).startswith("Nothing changed")
    assert st.update({"speech.server_url": "http://127.0.0.1:9000/v1"}).startswith("Changed")
    assert "speech engine" in speech_settings.describe(st.get())


# ----------------------------------------------------------------------------- novakit/voice/listen/engines.py
def test_language_and_engine_names():
    assert se.normalize_language("pt_BR") == "pt" and se.normalize_language("auto") == ""
    assert se.normalize_language("English") == "en"
    with pytest.raises(ValueError):
        se.normalize_language("english please")
    assert se.normalize_engine("whisper") == "whisper-turbo"
    with pytest.raises(ValueError):
        se.normalize_engine("siri")


def test_auto_engine_by_language(monkeypatch):
    monkeypatch.setattr(se, "installed", lambda spec: spec in ("parakeet-v2", "parakeet-v3"))
    monkeypatch.setattr(se, "problem", lambda spec: None if spec in ("parakeet-v2", "parakeet-v3") else "no")
    assert se.resolve("auto", "en") == "parakeet-v2"
    assert se.resolve("auto", "de") == "parakeet-v3"
    assert se.resolve("auto", "auto") == "parakeet-v3"
    assert se.resolve("auto", "ar") == "parakeet-v3"            # no Whisper installed
    monkeypatch.setattr(se, "problem", lambda spec: None)
    assert se.resolve("auto", "ar") == "whisper-turbo"
    assert se.resolve("parakeet-v3", "en") == "parakeet-v3"     # an explicit choice wins


def test_hash_checked_install(monkeypatch, tmp_path):
    import hashlib
    good = b"hello model"
    m = se.LocalModel("tiny", "tiny", "x/tiny", "rev", {"a.bin": ("a.bin", len(good), hashlib.sha256(good).hexdigest())},
                      "mlx")
    monkeypatch.setitem(se.MODELS, "tiny", m)
    monkeypatch.setattr(se, "MODELS_DIR", tmp_path)
    urls = []
    se.install("tiny", opener=lambda u: (urls.append(u), iter([good[:5], good[5:]]))[1], copies=[])
    assert (tmp_path / "tiny" / "a.bin").read_bytes() == good and urls == ["https://huggingface.co/x/tiny/resolve/rev/a.bin"]
    (tmp_path / "tiny" / "a.bin").unlink()
    with pytest.raises(se.SpeechError):
        se.install("tiny", opener=lambda u: iter([b"hello modeX"]), copies=[])
    assert not (tmp_path / "tiny" / "a.bin").exists()           # a bad file never looks installed
    assert not list((tmp_path / "tiny").glob("*.part"))


def test_loopback_only():
    assert se.loopback_url("http://127.0.0.1:8178/v1/") == "http://127.0.0.1:8178/v1"
    for bad in ("http://localhost:8178/v1", "http://10.1.1.1/v1", "ftp://127.0.0.1/", "http://u:p@127.0.0.1/v1"):
        with pytest.raises(se.SpeechError):
            se.loopback_url(bad)


def test_whisper_server_engine():
    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen["path"], seen["lang"] = self.path, b'name="language"\r\n\r\nen' in body
            out = json.dumps({"text": " open Slack "}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    eng = se.Engine("whisper-local", "en", f"http://127.0.0.1:{srv.server_port}/v1")
    assert eng.transcribe(np.zeros(1600, np.float32)) == "open Slack"
    assert seen == {"path": "/v1/audio/transcriptions", "lang": True}
    srv.server_close()


def test_clear_speech_errors():
    eng = se.Engine("whisper-local", "en", "http://127.0.0.1:9/v1")     # nothing listens on port 9
    with pytest.raises(se.SpeechError) as e:
        eng.transcribe(np.zeros(1600, np.float32))
    assert "No speech server answers" in e.value.message
    assert se.failure_message("parakeet-v2", RuntimeError("boom")).startswith("I heard you")
    assert se.failure_message("openai", TimeoutError()) == "The speech service timed out. Try again."


def test_ears_cleans_tags(monkeypatch):
    from novakit.voice.listen import ears

    class FakeEngine:
        spec = "fake"

        def __init__(self, *a, **k):
            pass

        def transcribe(self, audio):
            return "[BLANK_AUDIO]" if len(audio) == 16000 else "(cough) open Slack"
    monkeypatch.setattr(se, "Engine", FakeEngine)
    e = ears.Ears()
    assert e.name == "fake"
    assert e.transcribe(np.zeros(16000, np.float32)) == ""
    assert e.transcribe(np.zeros(800, np.float32)) == "open Slack"


# ----------------------------------------------------------------------------- novakit/voice/speak/voice_out.py
@pytest.mark.parametrize("rate", [0.8, 1.0, 1.25])
def test_voice_rate_keeps_pitch(rate):
    sr = 48000
    t = np.arange(sr * 2) / sr
    x = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    y = np.concatenate(list(voice_out.stretch_stream([x[i:i + 15360] for i in range(0, len(x), 15360)], rate)))
    assert abs(len(y) / sr - 2 / rate) < 0.06
    zc = np.sum(np.diff(np.sign(y[4800:-4800])) != 0) / (len(y) - 9600) * sr / 2
    assert abs(zc - 220) < 5
    assert not np.isnan(y).any()


def test_voice_settings_read(tmp_path):
    st = settings_mod.Settings(tmp_path / "s.json")
    assert voice_out.settings_of(st) == {"replies": True, "name": "alba", "rate": 1.0}
    st.update({"voice.replies": "off"})
    assert voice_out.settings_of(st)["replies"] is False


# ----------------------------------------------------------------------------- microphone picker
INPUTS = [{"uid": "BuiltIn", "name": "MacBook Pro Microphone", "default": True},
          {"uid": "A55C-3", "name": "Moon Microphone", "default": False}]


def test_resolve_microphone():
    assert audio_io.resolve_microphone("A55C-3", INPUTS)["name"] == "Moon Microphone"
    assert audio_io.resolve_microphone("moon microphone", INPUTS)["uid"] == "A55C-3"
    assert audio_io.resolve_microphone("Moon", INPUTS)["uid"] == "A55C-3"
    assert audio_io.resolve_microphone("AirPods", INPUTS) is None
    assert audio_io.resolve_microphone("", INPUTS) is None


class FakeProc:
    def __init__(self, rc=None):
        self.rc = self.returncode = rc
        self.stdout = self.stderr = None

    def poll(self):
        return self.rc

    def kill(self):
        self.rc = -9


def test_chosen_microphone_falls_back(monkeypatch):
    envs = []

    def fake_spawn(self):
        env = {}
        if self.mic_choice and not self._mic_failed:
            env["NOVA_MIC"] = self.mic_choice
        envs.append(env)
        self.proc = FakeProc()
        self.ready = audio_io.threading.Event()
        self.ready.set()
        self.last_frame = time.time() + 100
    monkeypatch.setattr(audio_io.AudioIO, "_spawn", fake_spawn)
    monkeypatch.setattr(audio_io, "HELPER", Path(__file__))     # the helper is faked: it need not be built
    a = audio_io.AudioIO(microphone="Moon")
    assert envs[0] == {"NOVA_MIC": "Moon"}
    a.proc = FakeProc(rc=audio_io.MIC_FAILED)          # found but would not open
    t0 = time.time()
    while len(envs) < 2 and time.time() - t0 < 5:
        time.sleep(0.05)
    a._closing = True
    assert envs[1] == {} and a._mic_failed
    assert "would not open" in a.microphone_note()
    a.input_device = {"fallback": True}
    a._mic_failed = False
    assert "not connected" in a.microphone_note()


def test_spawn_passes_the_choice(monkeypatch):
    seen = {}

    class P:
        def __init__(self, args, env=None, **k):
            seen["env"] = env
            self.stdout = self.stdin = self.stderr = None

        def poll(self):
            return None
    monkeypatch.setattr(audio_io.subprocess, "Popen", P)
    monkeypatch.setattr(audio_io.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda s: None})())
    a = audio_io.AudioIO.__new__(audio_io.AudioIO)
    a.echo_cancel, a.mic_choice, a._mic_failed = True, "Moon", False
    a._spawn()
    assert seen["env"]["NOVA_MIC"] == "Moon"
    a._mic_failed = True
    a._spawn()
    assert "NOVA_MIC" not in seen["env"]


# ----------------------------------------------------------------------------- Nova wiring (no audio, no model)
class Spoken:
    def __init__(self):
        self.speaking, self.flushed, self.played = False, 0, []

    def flush(self):
        self.flushed += 1

    def play(self, a):
        self.played.append(a)
        return len(self.played)


def bare_nova(tmp_path):
    from types import SimpleNamespace
    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    n._speech_settings0 = settings_mod.Settings(tmp_path / "s.json")
    n.brain = SimpleNamespace(settings=n._speech_settings0, hearing=SimpleNamespace(apply=lambda t: t),
                              approvals=None,
                              drop_approval=lambda why="": None)
    n.args = SimpleNamespace(voice="alba")
    n.audio, n.overlay, n.events = Spoken(), nova_overlay_state.NullOverlay(), queue.Queue()
    n.interrupt, n.voiceid, n.busy, n.awake_until = threading.Event(), None, True, 0
    n.listener = SimpleNamespace(ptt_active=False, utt=1)
    n.decider = SimpleNamespace(ask_choice=lambda *a: None, turn=lambda t: None)     # no model: the bare word still works
    return n


def test_partial_stop_acts_before_the_sentence_ends(tmp_path):
    n = bare_nova(tmp_path)
    n._on_partial("stop")
    assert n.interrupt.is_set() and n.audio.flushed == 1 and n.stop_note == "stop"


def test_partial_ignored_when_not_addressed(tmp_path):
    n = bare_nova(tmp_path)
    n.busy = False
    n._on_partial("stop the car over there")
    assert not n.interrupt.is_set() and n.events.empty()


def test_keyboard_answer_becomes_his_reply(tmp_path):
    n = bare_nova(tmp_path)
    n._key_answer(True)
    kind, audio, barge, spec = n.events.get_nowait()
    assert spec["text"] == "Yes, go ahead." and spec["ptt"] and spec["done"].is_set()
    # Return / Esc are armed by the real approvals store (Brain.approvals), not a made-up attribute
    from novakit.safety import approvals as safety_approvals
    n.brain.approvals = safety_approvals.Approvals(clock=lambda: 100.0)
    assert n._approval_token() is None
    n.brain.approvals.ask("step:send", "sends the message", 3)
    assert n._approval_token() == ("approval", "step:send", 100.0)
    n.brain.approvals.drop()                     # a stop: Return is the user's again
    assert n._approval_token() is None


def test_replies_off_are_written_not_spoken(tmp_path):
    n = bare_nova(tmp_path)
    n._speech_settings0.update({"voice.replies": False})
    q = queue.Queue()
    for s in ("Done.", nova_brain.ACK, "It is sunny.", None):
        q.put(s)
    text, interrupted = n.speak_stream(q, threading.Event())
    assert text == "Done. It is sunny." and not interrupted and n.audio.played == []
    n.test_reply()
    assert n.events.get_nowait()[0] == "voice_test"
