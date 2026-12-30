"""Hear: the microphone, the listener, speech recognition, hotkeys, listening modes, calls and voice ID.
Setup runs in the order Nova starts: speech recognition first, then the audio device and listener, then the modes."""

import os
import queue
import threading
import time
from collections import deque
import numpy as np
from novakit.core import telemetry
from novakit.core.log import log
from novakit.platform import mic_users
from novakit.platform.mac.notify import notify
from novakit.settings import Settings
from novakit.settings import meetings as meetings_settings
from novakit.speech.gate import Say, SayKind
from novakit.ui import control
from novakit.voice.listen import audio_io
from novakit.voice.listen import engines as speech_engines
from novakit.voice.listen import hotkeys
from novakit.voice.listen import listen_mode
from novakit.voice.listen import meeting as meeting_mod
from novakit.voice.listen import mic_turn
from novakit.voice.listen.audio_io import AudioIO
from novakit.voice.listen.ears import Ears
from novakit.voice.listen.listener import Listener, MIC_RATE
from novakit.app import meeting_parts
try:
    from novakit.voice.listen.voiceid import VoiceID
except Exception:
    VoiceID = None


def setup_ears(nova) -> None:
    """Speech recognition, loaded before anything else that listens."""
    log("Loading speech recognition...")
    nova._speech_settings0 = Settings()       # speech.*, voice.*, hotkeys.* (the brain's copy once it exists)
    _speech = nova._speech_settings0.get().get("speech") or {}
    nova.ears = Ears(_speech.get("engine", "auto"), _speech.get("language", "en"), _speech.get("server_url", ""),
                     bool(_speech.get("clean_mode", True)))
    log(f"  (speech engine {nova.ears.name})")
    if nova.ears.problem and nova.ears.ready:      # not ready = a new Mac: setup shows the download, no alert
        notify("Nova", nova.ears.problem)
    nova._ears_lock = threading.Lock()

def setup_audio(nova) -> None:
    """The audio device, the listener and the microphone watcher."""
    _speech = nova._speech_settings0.get().get("speech") or {}
    nova.audio = AudioIO(microphone=_speech.get("microphone", ""),
                         output=(nova._speech_settings0.get().get("voice") or {}).get("output", "auto"),
                         guest=bool(nova.other_listener()))     # started during a call: never open the microphone
    nova.audio.on_device = nova._on_mic_device
    nova.audio.on_sound = lambda samples, starts_in: nova.overlay.voice(samples, starts_in)    # the mascot's mouth
    if nova.audio.input_device:              # the helper reported before the callback existed: log it now
        nova._on_mic_device(dict(nova.audio.input_device))
    nova.events: queue.Queue = queue.Queue()
    _end = float(nova.args.silence) if nova.args.silence else float(_speech.get("end_silence_ms", 500)) / 1000
    nova.listener = Listener(nova.audio, nova.events, nova.overlay, _end)
    nova.listener.set_end_of_speech(_end, float(_speech.get("early_pause_ms", 120)) / 1000)
    nova.mic_turn = mic_turn.MicTurn(
        nova.audio, nova.mic_app, log=log, mine=lambda app: nova.brain.worked_in(app), wanted=lambda: nova.listener.talk_key or bool(
            getattr(nova, "meetings", None) and nova.meetings.listens_to_user()),
        listen_beside=lambda: nova._settings().get()["speech"]["when_mic_in_use"] == "listen",
        playing=lambda: mic_users.playing(nova.own_pids()))
    nova.audio.on_users = nova.mic_turn.look
    nova.mic_turn.start()
    nova.interrupt = threading.Event()
    nova.listener.on_barge_in = nova._barge_in

def setup_listener_hooks(nova) -> None:
    """What the listener calls when it hears something."""
    _speech = nova._speech_settings0.get().get("speech") or {}
    nova.listener.early = nova._transcribe
    nova.listener.turn = nova._turn_silence
    nova.listener.partial = nova._transcribe_partial      # act before the sentence ends
    nova.listener.on_partial = nova._on_partial
    nova.listener.awake = lambda: time.time() < nova.awake_until
    nova.listener.end_on_hum_ms = int(_speech.get("end_on_hum_ms", 750))
    nova._pre = None

def setup_turn_state(nova) -> None:
    """The state of the conversation turn, and the thread that takes what was said aside."""
    nova.started_awake = False
    nova.no_name = False
    nova.listener.on_speech_start = nova._on_speech_start
    nova.busy = False
    nova.listener.busy = lambda: nova.busy or nova._ahead_running
    nova.hush = threading.Event()
    nova.side_q: queue.Queue = queue.Queue()
    nova.listener.side = nova.side_q
    nova.inject_lock = threading.Lock()
    nova.injected: list = []
    nova.recent_said = deque(maxlen=12)
    threading.Thread(target=nova._side_worker, daemon=True).start()
    nova.awake_until = 0.0
    nova.last_speech_at = 0.0       # keep_warm: within 10 minutes of speech
    nova.last_active = 0.0
    nova.fresh_session = True
    nova.unfinished = ""            # question cut off by the user's own pause
    nova._passed: deque = deque(maxlen=50)    # (when, words) left alone as not for Nova (loop.passed_words)
    nova._turn_start = 0            # where the current turn begins in the conversation
    nova.pending_notices: list = []
    nova.ui_state = "sleeping"

def setup_modes_and_meetings(nova) -> None:
    """Listening mode, the call watcher and help in meetings."""
    # passive or active listening (listening.*); the talk key's tap and the voice commands switch it
    nova.listen_mode = listen_mode.ListenMode(nova.brain.settings, log=log)
    nova.listen_mode.on_change = nova._on_listen_mode
    nova.call_app, nova._mode_before_call = "", None
    nova.meeting_watch = meeting_mod.MeetingWatch(
        nova.brain.settings, nova._on_call_start, nova._on_call_end, log=log,
        own_pids=nova.own_pids, judge=lambda app: nova.meetings.p.judge(app) if nova.meetings else None)
    nova.meetings = nova.brain.meetings = None
    try:
        nova.meetings = nova.brain.meetings = meeting_parts.build(nova).start()
    except Exception as e:
        log(f"(help in meetings unavailable: {type(e).__name__}: {e})")
    nova.meeting_watch.start()

def start_hotkeys_and_watch(nova) -> None:
    """The keyboard shortcuts, the active mode as it was last, and the speech settings watcher."""
    nova._start_hotkeys()
    if nova.listen_mode.active:
        nova._on_listen_mode(listen_mode.ACTIVE, "as it was when Nova last ran")
    threading.Thread(target=nova._watch_speech_settings, daemon=True).start()

def setup_voiceid(nova) -> None:
    """Listening to the user voice only; inactive until they enroll."""
    nova.voiceid = None             # listening to the user's voice only; inactive until they enroll
    if VoiceID:
        try:
            nova.voiceid = VoiceID()
            if nova.voiceid.enrolled:
                threading.Thread(target=nova.voiceid.warm_up, daemon=True).start()
        except Exception as e:
            log(f"(voice ID unavailable: {e})")  # notified while Nova was quiet; shown in the next context


class HearMixin:
    def _on_speech_start(self):
        """Speech began: read the front app now, so it is ready the moment the user stops talking.
        Kept in memory only; it reaches the model only with a request addressed to Nova."""
        if self.paused:
            return
        self.last_speech_at = time.time()          # keep_warm runs within 10 minutes of speech
        self.started_awake = time.time() < self.awake_until
        if self.call_app:                          # almost always the call itself: looked at only if it is for Nova
            self._pre = None
            return
        box = {"t": time.time(), "thread": None}
        try:
            self.brain.open_line()                 # the connection to the model, open again while they talk
        except Exception:
            pass

        def work():
            box["view"] = self._front_view()
            box["commands"] = self._menu_commands()
        box["thread"] = threading.Thread(target=work, daemon=True)
        self._pre = box
        box["thread"].start()

    def quiet_for_call(self) -> bool:
        """Nothing is said aloud: a call, or any other app that records (it would record Nova's voice), unless Nova started that."""
        turn = getattr(self, "mic_turn", None)
        return bool(getattr(self, "call_app", "") or turn and turn.app and not turn.ours) and not meetings_settings.config(self.brain.settings)["speak"]

    def _on_call_start(self, app: str, sure: bool = True):
        """A call: Nova is called by its name or the talk key only, and silent. Its microphone: novakit/voice/listen/mic_turn.py."""
        self.call_app = app
        session = getattr(self, "live_session", None)
        if session is not None:
            session.stop("a call started")
        if self.listen_mode.active:
            self._mode_before_call = listen_mode.ACTIVE
            self.listen_mode.set(listen_mode.PASSIVE, f"in a call on {app}", source="meeting")
        self.awake_until = 0
        try:
            key = hotkeys.Shortcut.parse(str(self.brain.settings.get()["hotkeys"]["talk"])) or hotkeys.DEFAULT_TALK
            self.overlay.caption(f"In a call on {app}. Hold {key.display} to talk to me")
        except Exception:
            pass
        if getattr(self, "meetings", None) is not None:
            self.meetings.call_started(app, sure)
        self._publish_state(self.ui_state)

    def _on_call_end(self):
        self.call_app = ""
        if getattr(self, "meetings", None) is not None:
            self.meetings.call_ended()
        if self._mode_before_call == listen_mode.ACTIVE and not self.listen_mode.active:
            quiet = self.quiet_until       # back to how it listened; a silence asked for in the call stays
            self.listen_mode.set(listen_mode.ACTIVE, "the call ended", source="meeting")
            self.quiet_until = quiet
        self._mode_before_call = None
        self._publish_state(self.ui_state)

    def _speech_failed(self, e, awake: bool):
        """Clear speech errors (Freefall session.py): say what went wrong when the user was talking to Nova, keep the
        mascot red until speech works again, never a silent drop."""
        msg = speech_engines.failure_message(self.ears.name, e)
        log(f"  [speech error] {speech_engines.failure_reason(e)}")
        telemetry.error("speech", e)
        self.problem("speech", msg)
        if awake:
            self.outbox.offer(Say(msg, SayKind.PROBLEM))
    def _on_mic_device(self, info):
        note = self.audio.microphone_note()
        name = info.get("name") or "the default microphone"
        log(f"  (microphone: {name}{', the chosen one is not connected' if info.get('fallback') else ''})")
        if "out_rate" in info:
            log(f"  (speaker: {info.get('speaker') or 'default'}, {info['out_rate']} Hz; echo cancellation "
                f"{'on' if info.get('echo_cancel') else 'off'}; voice {'clean' if info.get('clean_voice') else 'call-processed'})")
        if note and note != getattr(self, "_mic_note", None):
            notify("Nova", note)
        self._mic_note = note
    def _watch_speech_settings(self):
        """speech.*, voice.* and the model choice apply as soon as they change, by voice or in the window
        (Settings.subscribe); listening.mode switched elsewhere is noticed the same way."""
        self._speech_lock = threading.Lock()
        self._speech_seen = (None, self.voice_name(), self.tts.ready)
        self._speech_waiter = None
        st = self._settings()
        for prefix in ("speech", "voice", "provider"):
            st.subscribe(prefix, self._apply_speech_settings)
        st.subscribe("listening", lambda _snap: self.listen_mode.sync())
        self._apply_speech_settings(st.snapshot())

    def _until_speech_ready(self):
        """A speech engine or a voice still downloading: look again every two seconds until both are ready."""
        while not (self.ears.ready and self.tts.ready):
            time.sleep(2)
            self._apply_speech_settings(self._settings().snapshot())

    def _apply_speech_settings(self, snap):
        with self._speech_lock:
            last, last_voice, had_voice = self._speech_seen
            try:
                sp = snap.get("speech") or {}
                key = (sp.get("engine", "auto"), sp.get("language", "en"), sp.get("server_url", ""),
                       bool(sp.get("clean_mode", True)))
                if (last is not None and key != last) or not self.ears.ready:   # not ready: a download may have finished
                    try:
                        with self._ears_lock:
                            changed = self.ears.configure(*key)
                        if changed:
                            log(f"  (speech engine now {self.ears.name})")
                        self.problem("speech_engine", None)
                    except (speech_engines.SpeechError, ValueError) as e:
                        if self.ears.ready:                  # still downloading: setup shows that, the mascot stays calm
                            self.problem("speech_engine", getattr(e, "message", str(e)))
                last = key
                if (sp.get("microphone") or "") != self.audio.mic_choice:
                    self.audio.set_microphone(sp.get("microphone") or "")
                self.audio.set_output((snap.get("voice") or {}).get("output", "auto"))
                self.listener.end_on_hum_ms = int(sp.get("end_on_hum_ms", 750))
                if not self.args.silence:                 # a --silence flag wins over the setting
                    self.listener.set_end_of_speech(float(sp.get("end_silence_ms", 500)) / 1000,
                                                    float(sp.get("early_pause_ms", 120)) / 1000)
                self.use_chosen_model()
                v = self.voice_name()
                if v != last_voice or self.tts.ready != had_voice:     # also when its download finished
                    last_voice, had_voice = v, self.tts.ready
                    log(f"  (voice now {v})")
                    threading.Thread(target=self._load_acks, daemon=True).start()
            except Exception as e:
                log(f"  (speech settings: {type(e).__name__})")
            self._speech_seen = (last, last_voice, had_voice)
            w = self._speech_waiter
            if not (self.ears.ready and self.tts.ready) and (w is None or not w.is_alive()):
                self._speech_waiter = threading.Thread(target=self._until_speech_ready, daemon=True)
                self._speech_waiter.start()

    # -------------------------------------------------------- keyboard shortcuts (hotkeys.*)
    def _start_hotkeys(self):
        """Hold to talk, open the window, stop, and Return / Esc for a pending yes. Listen-only (novakit/voice/listen/hotkeys.py)."""
        try:
            hotkeys.CONFIRM.on_answer = self._key_answer
            hotkeys.CONFIRM.pending = self._approval_token
            self.hotkeys = hotkeys.Hotkeys(self.brain.settings, self._ptt_down, self._ptt_up,
                                           self._hotkey_open, self._hotkey_stop, on_talk_tap=self._talk_tap,
                                           on_talk_cancel=self._ptt_cancel, on_meeting=self._meeting_key).start()
            if self.hotkeys.note:
                log(f"  (shortcuts: {self.hotkeys.note})")
                notify("Nova", self.hotkeys.note)
            log(f"  ({self.hotkeys.describe()})")
        except Exception as e:
            self.hotkeys = None
            log(f"(keyboard shortcuts unavailable: {type(e).__name__})")
    def _meeting_key(self, slot: str):
        """A meeting shortcut: what do I say, catch me up, or show and hide the meeting window."""
        if slot == "meeting_panel":
            threading.Thread(target=control.send, daemon=True,
                             args=({"cmd": "meeting_panel"}, control.menubar_socket_path(), 0.5)).start()
        elif self.meetings is not None:
            self.meetings.help("say" if slot == "meeting_say" else "catch_up")
    def _approval_token(self):
        """What Nova is waiting for a yes on, if anything (changes with each new request)."""
        b = self.brain
        ap = getattr(b, "approvals", None)
        p = ap.pending if ap is not None else None
        if p and not ap.expired():
            return ("approval", p.get("key"), p.get("at"))
        return None
    def _ptt_down(self):
        if self.paused:
            return
        self.awake_until = max(self.awake_until, time.time() + self.follow_up_s())
        if self.audio.speaking:                  # the talk keys stop Nova talking at once
            self._barge_in()
        self.listener.show_level = True
        self.overlay.state("listening")
        self.listener.ptt_down()
        self.mic_turn.look()                     # opens the microphone when another app has it
    def _ptt_up(self):
        self.listener.ptt_up()

    def _ptt_cancel(self):
        """Another key joined the talk key while it was held: a key combination, not talk. Dropped."""
        try:
            self.listener.ptt_cancel()
        except Exception:
            self.listener.ptt_up()

    # -------------------------------------------------------- listening modes (listening.*)
    def talk_key_words(self) -> str:
        try:
            hk = self.brain.settings.get().get("hotkeys") or {}
            return (hotkeys.Shortcut.parse(str(hk.get("talk") or "")) or hotkeys.DEFAULT_TALK).words
        except Exception:
            return "the talk key"

    def _talk_tap(self):
        """A tap of the talk key (hotkey thread): listen to everything, or only when called."""
        if self.paused:
            log("  (talk key tapped while listening is paused: nothing changed)")
            return
        mode = self.listen_mode.toggle(f"by {self.talk_key_words()}", source="talk key")
        self.say_mode(mode)

    def say_mode(self, mode: str, main_thread: bool = False):
        """The short confirmation ("Listening to everything."), made ahead of time so it plays at once. Without
        the clip the line is spoken by the main loop (which owns the voice model)."""
        clip = (getattr(self, "mode_clips", None) or {}).get(mode)
        line = listen_mode.LINES.get(mode, "")
        if clip is not None:
            self.audio.play(clip)
        elif main_thread:
            self.outbox.offer(Say(line, SayKind.MODE))
        elif line:
            self.events.put(("offer", Say(line, SayKind.MODE)))

    def _on_listen_mode(self, mode: str, how: str = ""):
        """Every switch, whoever made it: the mascot, the menu bar and the window show the mode; active keeps Nova
        awake and listening."""
        try:
            self.overlay.mode(mode)
        except Exception:
            pass
        if mode == listen_mode.ACTIVE and not getattr(self, "paused", False):
            self.called()                  # asked to listen: a sleep or a silence they asked for before is over
            self.quiet_until = 0.0
            self.awake_until = max(self.awake_until, time.time() + self.follow_up_s())
            self.listener.show_level = True
            if self.ui_state in ("sleeping", "waking"):
                self.overlay.state("listening")
        elif mode == listen_mode.PASSIVE:  # only when called: from now, not after the window
            self.awake_until = 0
            self.listener.show_level = False
            if self.ui_state == "listening":
                self.overlay.state("sleeping")
        self._publish_state(self.ui_state)

    def _hotkey_open(self):
        """The open shortcut (⇧⌘Space): the menu bar's command box, as in Freefall; the Nova window when the menu
        bar is not running."""
        def work():
            try:
                r = control.send({"cmd": "open_box"}, control.menubar_socket_path(), timeout=1.0)
                if r.get("ok"):
                    return
            except Exception:
                pass
            self.open_window("thread")
        threading.Thread(target=work, daemon=True).start()

    def _hotkey_stop(self):
        """The optional stop shortcut: like saying stop."""
        log("  [stop shortcut]")
        self.halt("the stop shortcut", "stop")
        if self.companion:
            try:
                self.companion.hide()
            except Exception:
                pass

    def _key_answer(self, yes: bool):
        """Return (yes) or Esc (no) while Nova waits for a yes: handled exactly like a spoken answer."""
        text = "Yes, go ahead." if yes else "No, cancel that."
        log(f"  [{'Return' if yes else 'Esc'} key: {text}]")
        done = threading.Event()
        done.set()
        ev = ("speech", np.zeros(MIC_RATE // 10, dtype=np.float32), False,
              {"done": done, "text": text, "ptt": True, "typed": True, "answer": yes})
        # A question asked while the task still runs: the answer goes to the task, not behind it.
        (self.side_q if getattr(self, "busy", False) and self._question_waiting() else self.events).put(ev)
    def follow_up_s(self) -> float:
        """How long Nova keeps listening without its name after the last exchange (setting stay_awake_min).
        In a call: none, so what is said on the call is never taken as a request without the name or the key."""
        if getattr(self, "call_app", ""):
            return 0.0
        try:
            return float(self.brain.settings.snapshot().get("stay_awake_min") or 3) * 60
        except Exception:
            return 180.0

    def own_pids(self) -> set[int]:
        return {os.getpid(), getattr(self, "audio", None) and self.audio.helper_pid() or 0}

    def models_in_use(self) -> bool:
        """Nothing may be unloaded now: another app records from the microphone, a call or meeting is on, Nova speaks or
        works, or the owner is talking."""
        own = self.own_pids()
        return bool(self.owner_occupied() or self.audio.speaking or self.meeting_on()
                    or any(u["pid"] not in own for u in mic_users.recording()))

    def meeting_on(self) -> bool:
        """A meeting is followed or its notes are being written."""
        meetings = getattr(self, "meetings", None)
        return bool(meetings and meetings.state != "off")

    def other_listener(self) -> str:
        """Another app the user may be talking to instead of Nova: one that records from the microphone now (a dictation, a
        call, a recorder), or "". Not one that records because Nova started it, nor one the user told Nova to ignore: it may
        hold the microphone all day."""
        turn = getattr(self, "mic_turn", None)
        started = {a.lower() for a in turn.started} if turn else set()
        return mic_users.elsewhere(self.own_pids(), {*meetings_settings.config(self._settings())["ignore_apps"], *started})

    def owner_occupied(self) -> bool:
        """The owner is talking, Nova is working or speaking, or they are in a call (or another app records): a reminder's
        repeat waits for the next quiet moment."""
        listener = getattr(self, "listener", None)
        return bool(self.other_listener() or self.quiet_for_call() or getattr(self, "busy", False)
                    or getattr(listener, "in_speech", False))

    def mic_app(self) -> str:
        """The app that has the microphone now, whoever started it, or ""."""
        return self.other_listener() or mic_users.elsewhere(self.own_pids(), meetings_settings.config(self._settings())["ignore_apps"])

    def _publish_state(self, state):
        """Window and menu bar follow the mascot's state."""
        self.ui_state = state
        if getattr(self, "wiring", None):
            self.wiring.state(state)            # "acting" shows the companion's stop pill
        if getattr(self, "ui", None):
            self.ui.publish("state", {"state": state, "mode": self._mode_name()})
        if getattr(self, "menubar", None):
            threading.Thread(target=control.send, daemon=True, args=(
                {"cmd": "state", "state": state, "listening": not self.paused, "mode": self._mode_name()},
                control.menubar_socket_path(), 0.5)).start()
    def _mode_name(self) -> str:
        lm = getattr(self, "listen_mode", None)
        try:
            return lm.mode if lm is not None else listen_mode.PASSIVE
        except Exception:
            return listen_mode.PASSIVE

    # -------------------------------------------------------- menu bar and window commands for listening and speech
    def _cmd_status(self, cmd: dict) -> dict:
        return {"ok": True, "running": True, "listening": not self.paused, "state": self.ui_state,
                "mode": self._mode_name()}

    def _cmd_listen_mode(self, cmd: dict) -> dict:
        """The menu bar's "Listen to everything"."""
        if self.paused:
            return {"ok": False, "error": "Listening is paused. Resume it from the menu first."}
        want = str(cmd.get("mode") or "")
        if want not in listen_mode.MODES:
            want = listen_mode.PASSIVE if self.listen_mode.active else listen_mode.ACTIVE
        self.listen_mode.set(want, "from the menu bar", source="menu bar")
        self.say_mode(want)
        return {"ok": True, "mode": self._mode_name()}

    def _cmd_pause_listening(self, cmd: dict) -> dict:
        self.paused = True
        self.go_to_sleep("listening paused from the menu bar")
        self.overlay.state("sleeping")
        log("  (listening paused from the menu bar)")
        return {"ok": True}

    def _cmd_resume_listening(self, cmd: dict) -> dict:
        self.paused = False
        self.outbox.rest()                      # the face, the window and the menu bar say so too
        log("  (listening resumed)")
        return {"ok": True}

    def _cmd_meeting(self, cmd: dict) -> dict:
        if getattr(self, "meetings", None) is None:
            return {"ok": False, "error": "Help in meetings is not available."}
        return self.meetings.handle(cmd)

    # Settings > Voice and Shortcuts (speech.*, voice.*, hotkeys.*): helpers the window can call.
    def _cmd_list_microphones(self, cmd: dict) -> dict:
        return {"ok": True, "inputs": audio_io.list_inputs(), "in_use": self.audio.input_device,
                "note": (f"{self.mic_turn.app} has the microphone now, so mine is closed." if self.mic_turn.app
                         else self.audio.microphone_note())}

    def _cmd_record_shortcut(self, cmd: dict) -> dict:
        hk = (self.brain.settings.get().get("hotkeys") or {})
        return {"ok": True, **hotkeys.record(cmd.get("key_code"), int(cmd.get("flags") or 0), cmd.get("js"),
                                             str(cmd.get("slot") or "talk"), hk)}

    def _cmd_speech_engines(self, cmd: dict) -> dict:
        return {"ok": True, "engines": speech_engines.catalog(), "in_use": self.ears.name}

    def _cmd_install_speech_model(self, cmd: dict) -> dict:
        spec = str(cmd.get("engine") or "")

        def work():
            try:
                speech_engines.install(spec)
                notify("Nova", f"The {spec} speech model is ready.")
            except Exception as e:
                notify("Nova", getattr(e, "message", f"Could not download {spec}."))
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "message": f"Downloading {spec}."}
