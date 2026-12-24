"""The Nova object: builds every part (audio, ears, voice, brain, overlay, window, hotkeys, proactive checks)
and holds the state they share. Its behaviour lives in mixins: app/loop.py, app/conversation.py,
app/commands.py, app/transcribe.py, voice/speak/player.py."""

import os
import queue
import signal
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
import numpy as np
from novakit.brain.keyring import KeyRing
from novakit.voice.listen.ears import Ears
from novakit.voice.speak.pocket import PocketVoice
from novakit.voice.listen.audio_io import AudioIO
try:
    from novakit.ui.overlay.client import Overlay
except Exception:  # overlay not built yet
    Overlay = None
try:
    from novakit.integrations import connectors
    from novakit.integrations.connectors import google as gmail
except Exception:
    connectors = gmail = None
from novakit.core import user as user_profile
from novakit.settings import Settings, background_model
from novakit.brain.memory import reflect
from novakit.assistant import proactive
try:
    from novakit.ui import control as ui_control
    from novakit.ui.server import start_server as start_ui_server
except Exception:
    ui_control = start_ui_server = None
from novakit.assistant import activity as activity_mod
from novakit.assistant import schedule as schedule_mod
from novakit.assistant import location as location_mod
from novakit.hands import guide as guide_mod
from novakit.ui import companion_wiring
from novakit.hands import screen_run
from novakit.hands import computer
from novakit.app import instant
from novakit.voice.listen import listen_mode
from novakit.voice.listen import mic_turn
from novakit.voice.listen import meeting as meeting_mod
from novakit.app import meeting_parts
from novakit.brain.decide import notes
from novakit.brain.decide import local as local_decider  # the local decision model (decider.*)
from novakit.settings import meetings as meetings_settings
from novakit.assistant import todo as todo_mod
from novakit.assistant import catchup  # while you were away: what came due during a sleep or while Nova was off
from novakit.integrations import delegate, mailcal  # the user's own Claude Code and Codex; their mail and calendar
from novakit.integrations import mcp_server  # other agents use Nova's screen (off unless mcp.enabled)
from novakit.integrations import service_accounts  # what the user connected to programs of theirs
try:
    from novakit.integrations import agents_bridge    # Hermes and OpenClaw share memory with Nova, jobs handed to them
except Exception:                       # Nova runs without it
    agents_bridge = None
from novakit.hands import kblayout
from novakit.hands import ax
try:
    from novakit.ui.overlay.companion_client import Companion
except Exception:
    Companion = None
try:
    from novakit.voice.listen.voiceid import VoiceID
except Exception:
    VoiceID = None
from novakit.core.log import log
from novakit.brain.brain import Brain
from novakit.app.commands import CommandsMixin
from novakit.app.conversation import ConversationMixin
from novakit.voice.listen.listener import Listener, MIC_RATE
from novakit.app.loop import LoopMixin
from novakit.platform import mic_users
from novakit.platform.mac.notify import notify
from novakit.ui.overlay_state import NullOverlay, StateTap
from novakit.voice.speak.player import SpeechMixin
from novakit.app.startup import migrate_settings_once, model_label
from novakit.app.transcribe import TranscribeMixin
from novakit.app.problems import ProblemsMixin
from novakit.app.first_run import FirstRunMixin
from novakit.brain.providers import runtime_errors
from novakit.core import paths
from novakit.setup import flow as setup_flow
from novakit.assistant import proactive as pro
from novakit.brain.memory import history as history_mod
from novakit.hands import wire as handswire
from novakit.ui import box
from novakit.ui import control
from novakit.voice.listen import audio_io
from novakit.voice.listen import engines as speech_engines
from novakit.voice.listen import hotkeys
from novakit.voice.speak import voice_out


class Nova(LoopMixin, ConversationMixin, CommandsMixin, TranscribeMixin, SpeechMixin, ProblemsMixin, FirstRunMixin):
    def __init__(self, args):
        self.args = args
        self.first_audio_at = None    # speech outside a conversation (a reminder, the brief) reads this too
        t0 = time.perf_counter()
        self.overlay = NullOverlay()
        if Overlay and not args.no_overlay:
            try:
                self.overlay = Overlay(on_event=self._overlay_event,
                                       debug_capturable=screen_run.own_windows_on())   # capture.own_windows
            except Exception as e:
                log(f"(overlay unavailable: {e})")
        self.ui_state = "sleeping"
        self.overlay = StateTap(self.overlay, self._publish_state)
        self.overlay.state("sleeping")
        log("Loading speech recognition...")
        self._speech_settings0 = Settings()       # speech.*, voice.*, hotkeys.* (the brain's copy once it exists)
        _speech = self._speech_settings0.get().get("speech") or {}
        self.ears = Ears(_speech.get("engine", "auto"), _speech.get("language", "en"), _speech.get("server_url", ""),
                         bool(_speech.get("clean_mode", True)))
        log(f"  (speech engine {self.ears.name})")
        if self.ears.problem and self.ears.ready:      # not ready = a new Mac: setup shows the download, no alert
            notify("Nova", self.ears.problem)
        self._ears_lock = threading.Lock()
        log("Loading voice...")
        self.tts = PocketVoice()
        list(self.tts.stream("Ready.", args.voice))     # loads and warms it; nothing when not downloaded yet
        self.ack = self.on_it = self.hello = None
        self.fillers = []
        threading.Thread(target=self._load_acks, daemon=True).start()
        self.acked_this_turn = False
        self.keys = KeyRing(args.key)
        self.brain = Brain(args, self.keys, self.overlay)
        self.brain.nova = self
        self.brain.fast.downloads = Path.home() / "Downloads"      # act says which files a step saved there
        user_profile.attach(self.brain.settings)      # the name every prompt and label reads (user.name)
        for what in migrate_settings_once(self.brain.settings):
            log(f"  (settings: {what}, once)")
        if agents_bridge is not None:
            agents_bridge.attach(self, log=log)    # finds Hermes and OpenClaw, imports and shares (background)
        try:
            kblayout.refresh()          # the keyboard layout is read on the main thread only (Text Input Sources)
        except Exception:
            pass
        self._kb_checked = time.monotonic()
        self.proactive = None
        if not args.no_proactive:
            try:
                st = self.brain.settings
                think = proactive.make_claude_think(
                    lambda: self.keys.client, model=lambda: background_model(st.get()),
                    extra_context=self.brain.memory.prompt_block,
                    on_success=lambda: runtime_errors.TRACKER.succeeded(getattr(self.keys, "vendor", "") or "anthropic"))
                services = delegate.get(self.brain).services
                services.read_elsewhere = self._mail_read_here
                self.proactive = proactive.Proactive(self.brain.store, st, connectors, think, self.deliver, services=services,
                                                     mailcal=mailcal.get(self.brain))
            except Exception as e:
                log(f"(proactive engine unavailable: {e})")
        threading.Thread(target=self._catch_up_reflection, daemon=True).start()
        self.audio = AudioIO(microphone=_speech.get("microphone", ""),
                             output=(self._speech_settings0.get().get("voice") or {}).get("output", "auto"),
                             guest=bool(self.other_listener()))     # started during a call: never open the microphone
        self.audio.on_device = self._on_mic_device
        if self.audio.input_device:              # the helper reported before the callback existed: log it now
            self._on_mic_device(dict(self.audio.input_device))
        self.events: queue.Queue = queue.Queue()
        _end = float(args.silence) if args.silence else float(_speech.get("end_silence_ms", 500)) / 1000
        self.listener = Listener(self.audio, self.events, self.overlay, _end)
        self.listener.set_end_of_speech(_end, float(_speech.get("early_pause_ms", 190)) / 1000)
        self.mic_turn = mic_turn.MicTurn(
            self.audio, self.mic_app, log=log, mine=lambda app: self.brain.worked_in(app), wanted=lambda: self.listener.talk_key or bool(
                getattr(self, "meetings", None) and self.meetings.listens_to_user()),
            listen_beside=lambda: self._settings().get()["speech"]["when_mic_in_use"] == "listen")
        self.audio.on_users = self.mic_turn.look
        self.mic_turn.start()
        self.interrupt = threading.Event()
        self.listener.on_barge_in = self._barge_in
        self._problems, self._problems_lock = {}, threading.Lock()
        self.brain.on_problem = lambda k, m: self.problem(k, m)
        runtime_errors.TRACKER.listen(self.model_ok)    # any working model call clears its connection problems
        threading.Thread(target=self._watch_health, daemon=True).start()
        self.listener.early = self._transcribe
        self.listener.turn = self._turn_silence
        self.listener.partial = self._transcribe_partial      # act before the sentence ends
        self.listener.on_partial = self._on_partial
        self.listener.awake = lambda: time.time() < self.awake_until
        self.listener.end_on_hum_ms = int(_speech.get("end_on_hum_ms", 750))
        self._pre = None
        # The local decision model on its own thread (decider.*): beside the router in shadow, and the quick intent
        # of short speech (decider.intent). Loaded now when the intent is on, so the first utterance has it.
        self.decider = local_decider.LocalDecider(self.brain.settings, log=log)
        if getattr(self.brain, "agents", None) is not None:
            self.brain.agents.sort = notes.Sorter(self.decider)     # what other agents' notes are about
        if self.decider.intent_mode() != "off":
            self.decider.warm()
        self.started_awake = False
        self.no_name = False
        self.listener.on_speech_start = self._on_speech_start
        self.busy = False
        self.listener.busy = lambda: self.busy or self._ahead_running
        self.hush = threading.Event()
        self.side_q: queue.Queue = queue.Queue()
        self.listener.side = self.side_q
        self.inject_lock = threading.Lock()
        self.injected: list = []
        self.recent_said = deque(maxlen=12)
        threading.Thread(target=self._side_worker, daemon=True).start()
        self.awake_until = 0.0
        self.last_speech_at = 0.0       # keep_warm: within 10 minutes of speech
        self.last_active = 0.0
        self.fresh_session = True
        self.unfinished = ""            # question cut off by the user's own pause
        self._passed: deque = deque(maxlen=50)    # (when, words) left alone as not for Nova (loop.passed_words)
        self._turn_start = 0            # where the current turn begins in the conversation
        self.pending_notices: list = []
        self.ui_state = "sleeping"
        # A sleep or time Nova was not running is a gap; what came due in it is told once, grouped (catch_up.*).
        self.away = catchup.Away(self.brain.store, self.brain.settings, log=log)
        self.away.startup()
        self.todo = todo_mod.Todo(self.brain.store)
        self.activity = activity_mod.Activity().start()
        self._later: list = []            # scheduled requests waiting for the end of a call or a dictation (on_schedule)
        self.schedules = schedule_mod.Schedules(
            self.brain.store, lambda *due: self.events.put(("schedule", due)), find=schedule_mod.finder(self.brain),
            held=self.away.held, log=log, changed=lambda: getattr(self, "ui", None) and self.ui.publish("task", {}))
        self.brain.schedules = self.schedules
        # Where the user is (city level): looked-up times follow the Mac, web search and "near me" use the city. Never
        # blocks startup: the first fix, the permission heads-up and the checks run on the locator's thread.
        try:
            self.location = location_mod.Locator(settings=self.brain.settings,
                                                 say=lambda t: self.events.put(("say", t)))
            self.location.listeners.append(self.schedules.place_changed)
            self.brain.location = self.location.start()
        except Exception as e:                 # without a location, search uses the settings
            self.location = self.brain.location = None
            log(f"(location unavailable: {type(e).__name__})")
        self.schedules.start()
        self.brain.activity = self.activity
        self.reminders = todo_mod.Reminders(self.todo, lambda t, text: self.events.put(("todo_due", (t, text))),
                                            held=self.away.held).start()
        self.timers = instant.Timers(lambda label: (notify("Nova", f"{label}: time is up."),
                                                    self.events.put(("say_asked", f"{label}: time is up."))),
                                     store=self.brain.store, held=self.away.held)
        if self.proactive:
            self.proactive.held = self.away.held
        self.catch_up = catchup.CatchUp(self.brain.store, self.brain.settings, self.away, todo=self.todo,
                                        schedules=self.schedules, timers=self.timers, proactive=self.proactive,
                                        emit=lambda p: self.events.put(("catch_up", p)), show=self.show_catch_up,
                                        present=proactive.screen_is_on, quiet=self.in_quiet_hours,
                                        user=user_profile.name, log=log).start()
        self.companion = None
        if Companion and not args.no_overlay:
            try:
                self.companion = Companion(debug_capturable=screen_run.own_windows_on())
                self.brain.fast.companion = self.companion
                self.brain.guide = guide_mod.Guide(self.brain.fast, self.companion,
                                                   say=lambda t: self.events.put(("guide_say", t)),
                                                   on_done=lambda r: self.events.put(("guide_done", r)))
            except Exception as e:
                log(f"(companion cursor unavailable: {e})")
        self.wiring = None                 # drawings, answer card, pills and bubble (novakit/ui/companion_wiring.py)
        if self.companion:
            try:
                self.wiring = self.brain.wiring = companion_wiring.attach(self)
            except Exception as e:
                log(f"(drawings unavailable: {e})")
        threading.Thread(target=self._enable_web_ax, daemon=True).start()
        threading.Thread(target=self._learn_services, daemon=True, name="nova-services-scan").start()
        self.start_ui()
        # passive or active listening (listening.*); the talk key's tap and the voice commands switch it
        self.listen_mode = listen_mode.ListenMode(self.brain.settings, log=log)
        self.listen_mode.on_change = self._on_listen_mode
        self.call_app, self._mode_before_call = "", None
        self.meeting_watch = meeting_mod.MeetingWatch(
            self.brain.settings, self._on_call_start, self._on_call_end, log=log,
            own_pids=self.own_pids, judge=lambda app: self.meetings.p.judge(app) if self.meetings else None)
        self.meetings = self.brain.meetings = None
        try:
            self.meetings = self.brain.meetings = meeting_parts.build(self).start()
        except Exception as e:
            log(f"(help in meetings unavailable: {type(e).__name__}: {e})")
        self.meeting_watch.start()
        self._start_hotkeys()
        if self.listen_mode.active:
            self._on_listen_mode(listen_mode.ACTIVE, "as it was when Nova last ran")
        threading.Thread(target=self._watch_speech_settings, daemon=True).start()
        if not computer.can_post_events() and not self._setup_pending():   # setup asks for it at its own step
            computer.request_post_events()
            subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])
            notify("Nova needs one switch", "In Accessibility, turn on Nova so I can use the mouse and keyboard.")
            log("(asked for Accessibility so Nova can use the mouse and keyboard)")
        self.voiceid = None             # listening to the user's voice only; inactive until they enroll
        if VoiceID:
            try:
                self.voiceid = VoiceID()
                if self.voiceid.enrolled:
                    threading.Thread(target=self.voiceid.warm_up, daemon=True).start()
            except Exception as e:
                log(f"(voice ID unavailable: {e})")  # notified while Nova was quiet; shown in the next context
        # Started last, once the event queue, interrupt and wiring they use exist. Each stays off unless its
        # setting is on (mcp.enabled); the kill switch (Esc twice) runs from launch.
        try:
            handswire.wire(self.brain)
        except Exception as e:
            log(f"(kill switch unavailable: {type(e).__name__})")
        self.live_session = None
        self._live_armed, self._live_retry_at = True, 0.0
        try:
            self.mcp = mcp_server.attach(self, log)
        except Exception as e:                 # an optional server never stops Nova from starting
            self.mcp = None
            log(f"(MCP server unavailable: {type(e).__name__})")
        log(f"Ready in {time.perf_counter() - t0:.1f}s. Model: {model_label(self.keys, args)}, keys: "
            f"{', '.join(n for n, _ in self.keys.entries)}")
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
            self._decider_prepare(box["view"])      # the local decider reads the same view now (decider.*)
        box["thread"] = threading.Thread(target=work, daemon=True)
        self._pre = box
        box["thread"].start()
    def _task_running(self) -> bool:
        """A turn is in progress (the model working, tool rounds)."""
        return bool(self.busy)
    def _watch_health(self):
        """Problems Nova notices on its own: the microphone going silent, last night's self-check."""
        alert = Path.home() / "Library/Application Support/Nova/nightly/alert.txt"
        was_on, off_since = True, None
        while True:
            time.sleep(3)
            try:                              # opening the laptop: Nova says hello first
                on = pro.screen_is_on()
                if not on and was_on:
                    off_since = time.time()
                elif on and not was_on and off_since and time.time() - off_since > 300 and self.hello is not None:
                    time.sleep(1.0)
                    log("  (welcome back)")
                    self.overlay.state("waking")
                    self.audio.play(self.hello)
                    self.overlay.state("listening")
                    self.awake_until = time.time() + self.follow_up_s()
                    self.listener.show_level = True
                was_on = on
            except Exception:
                pass
            try:
                lf = getattr(self.listener, "last_frame", time.time())
                self.problem("mic", "My microphone stopped working" if time.time() - lf > 6 else None,
                             speak=False)
                if alert.exists():
                    self.problem("selfcheck", "My nightly self-check found a problem")
            except Exception:
                pass
    # -------------------------------------------------------- speech output settings (voice.*)
    def _settings(self):
        b = getattr(self, "brain", None)
        return b.settings if b is not None else self._speech_settings0
    def voice_name(self) -> str:
        """The chosen voice (setting voice.name), else the command-line voice."""
        return voice_out.settings_of(self._settings())["name"] or self.args.voice
    def replies_on(self) -> bool:
        if self.quiet_for_call():
            return False                        # in a call: replies are shown, never spoken over it
        return getattr(self, "_force_replies", False) or voice_out.settings_of(self._settings())["replies"]

    def quiet_for_call(self) -> bool:
        """Nothing is said aloud: a call, or any other app that records (it would record Nova's voice), unless Nova started that."""
        turn = getattr(self, "mic_turn", None)
        return bool(getattr(self, "call_app", "") or turn and turn.app and not turn.ours) and not meetings_settings.config(self.brain.settings)["speak"]

    def _on_call_start(self, app: str, sure: bool = True):
        """A call: Nova is called by its name or the talk key only, and silent. Its microphone: novakit/voice/listen/mic_turn.py."""
        self.call_app = app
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
            self.listen_mode.set(listen_mode.ACTIVE, "the call ended", source="meeting")
        self._mode_before_call = None
        self._publish_state(self.ui_state)
    def _setup_pending(self) -> bool:
        """True while first-run setup is not finished: setup asks for permissions at its own step, so Nova
        does not pop System Settings over it at start."""
        try:
            return setup_flow.needs_setup(paths.DATA)
        except Exception:
            return False
    def _speech_failed(self, e, awake: bool):
        """Clear speech errors (Freefall session.py): say what went wrong when the user was talking to Nova, keep the
        mascot red until speech works again, never a silent drop."""
        msg = speech_engines.failure_message(self.ears.name, e)
        log(f"  [speech error] {speech_engines.failure_reason(e)}")
        self.problem("speech", msg)
        if awake:
            self.say_aside(msg)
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
        """Apply speech.*, voice.* changes made by voice or in the window, within two seconds."""
        last, last_voice, had_voice = None, self.voice_name(), self.tts.ready
        while True:
            time.sleep(2)
            try:
                sp = self._settings().get().get("speech") or {}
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
                self.audio.set_output((self._settings().get().get("voice") or {}).get("output", "auto"))
                self.listener.end_on_hum_ms = int(sp.get("end_on_hum_ms", 750))
                if not self.args.silence:                 # a --silence flag wins over the setting
                    self.listener.set_end_of_speech(float(sp.get("end_silence_ms", 500)) / 1000,
                                                    float(sp.get("early_pause_ms", 190)) / 1000)
                self.use_chosen_model()
                v = self.voice_name()
                if v != last_voice or self.tts.ready != had_voice:     # also when its download finished
                    last_voice, had_voice = v, self.tts.ready
                    log(f"  (voice now {v})")
                    threading.Thread(target=self._load_acks, daemon=True).start()
            except Exception as e:
                log(f"  (speech settings: {type(e).__name__})")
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
            threading.Thread(target=ui_control.send, daemon=True,
                             args=({"cmd": "meeting_panel"}, ui_control.menubar_socket_path(), 0.5)).start()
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
            self._say(line)
        elif line:
            self.events.put(("mode_say", line))

    def _on_listen_mode(self, mode: str, how: str = ""):
        """Every switch, whoever made it: the mascot, the menu bar and the window show the mode; active keeps Nova
        awake and listening."""
        try:
            self.overlay.mode(mode)
        except Exception:
            pass
        if mode == listen_mode.ACTIVE:
            self.awake_until = max(self.awake_until, time.time() + self.follow_up_s())
            self.listener.show_level = True
            if self.ui_state in ("sleeping", "waking"):
                self.overlay.state("listening")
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
        self.stop_note = "stop"
        self.brain.drop_approval("stop")           # a yes after a stop approves nothing
        self.interrupt.set()
        self.audio.flush()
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
        self.events.put(("speech", np.zeros(MIC_RATE // 10, dtype=np.float32), False,
                         {"done": done, "text": text, "ptt": True, "typed": True}))
    def follow_up_s(self) -> float:
        """How long Nova keeps listening without its name after the last exchange (setting stay_awake_min).
        In a call: none, so what is said on the call is never taken as a request without the name or the key."""
        if getattr(self, "call_app", ""):
            return 0.0
        try:
            return float(self.brain.settings.get().get("stay_awake_min") or 3) * 60
        except Exception:
            return 180.0
    def _front_view(self):
        try:
            return self.brain.fast.see(max_items=70)
        except Exception:
            return None
    def _enable_web_ax(self):
        """Chrome, Slack and other Chromium apps build their page accessibility tree only when asked."""
        try:
            from AppKit import NSWorkspace
            for a in NSWorkspace.sharedWorkspace().runningApplications():
                bid = str(a.bundleIdentifier() or "")
                if any(k in bid for k in ("chrome", "Chrome", "slack", "Slack", "electron", "VSCode", "notion",
                                          "Notion", "discord", "brave", "Brave", "edgemac", "whatsapp", "Cursor")):
                    ax.enable_web_ax(int(a.processIdentifier()))
        except Exception:
            pass
    @staticmethod
    def _mail_read_here() -> list[str]:
        """The addresses whose mail and calendar Nova reads itself, so the look at the services leaves them out."""
        return connectors.google.signed_in_emails()

    def _connections(self, do: str) -> dict:
        services = delegate.get(self.brain).services
        if do == "look":
            services.look_again()
        elif do == "due" and not services.scanning:
            threading.Thread(target=self._learn_services, daemon=True, name="nova-services-scan").start()
        return {"ok": True, "looking": do != "status" or services.scanning}

    def _learn_services(self):
        """Which services the user connected to a program of theirs, so Nova uses those and asks for no sign-in of its own.
        Looked at once and kept; only a place that changed is looked at again."""
        try:
            rows = delegate.get(self.brain).services.scan()
            if rows:
                log(f"  (their services: {service_accounts.summary(rows)})")
        except Exception as e:
            log(f"  (their services are unknown: {type(e).__name__})")

    def _overlay_event(self, ev: dict):
        """Mascot events (background thread): double-click opens the Nova window."""
        if ev.get("event") == "open_window":
            self.open_window()
    def open_window(self, section="thread"):
        if not ui_control:
            return "The Nova window is not available."
        r = ui_control.send({"cmd": "open", "section": section}, ui_control.menubar_socket_path())
        return "Opened." if r.get("ok") else f"Could not open the window: {r.get('error')}"
    def start_ui(self):
        """Window server (inside Nova), control socket for the menu bar, and the menu bar process."""
        self.ui = None
        self.menubar = None
        self.paused = False
        if not (ui_control and start_ui_server):
            return
        try:
            b = self.brain
            self.ui = start_ui_server(store=b.store, memory=b.memory, skills=b.skills, settings=b.settings)
        except Exception as e:
            log(f"(window server unavailable: {e})")
        try:                              # task history: six clocks per action and the live step list
            self.history = history_mod.instrument(self)
        except Exception as e:
            self.history = None
            log(f"(task history unavailable: {e})")
        try:
            self.control = ui_control.ControlServer(self.on_control).start()
        except Exception as e:
            log(f"(control socket unavailable: {e})")
        try:
            self.menubar = subprocess.Popen([paths.python(), "-m", "novakit.ui.menubar"], cwd=str(paths.ROOT),
                                            stdout=subprocess.DEVNULL, stderr=open(paths.LOG_DIR / "menubar.log", "ab"))
        except Exception as e:
            log(f"(menu bar unavailable: {e})")
    def on_control(self, cmd: dict):
        c = cmd.get("cmd")
        if c in ("ask", "listen", "stop", "retry", "live", "permissions"):   # the menu bar box (novakit/ui/box.py)
            return box.handle(self, cmd)
        if c == "status":
            return {"ok": True, "running": True, "listening": not self.paused, "state": self.ui_state,
                    "mode": self._mode_name()}
        if c == "listen_mode":                 # the menu bar's "Listen to everything"
            want = str(cmd.get("mode") or "")
            if want not in listen_mode.MODES:
                want = listen_mode.PASSIVE if self.listen_mode.active else listen_mode.ACTIVE
            self.listen_mode.set(want, "from the menu bar", source="menu bar")
            self.say_mode(want)
            return {"ok": True, "mode": self._mode_name()}
        if c == "pause_listening":
            self.paused = True
            self.go_to_sleep("listening paused from the menu bar")
            self.overlay.state("sleeping")
            log("  (listening paused from the menu bar)")
            return {"ok": True}
        if c == "resume_listening":
            self.paused = False
            log("  (listening resumed)")
            return {"ok": True}
        if c == "brief_now":
            if self.proactive:
                threading.Thread(target=lambda: (lambda n: n and self.events.put(("notice", {**n, "spoken": n.get("spoken")})))(
                    self.proactive.run_brief_now(deliver=False)), daemon=True).start()
            return {"ok": True}
        if c == "meeting":
            if getattr(self, "meetings", None) is None:
                return {"ok": False, "error": "Help in meetings is not available."}
            return self.meetings.handle(cmd)
        if c == "quit":
            # SIGINT ends run() like Ctrl+C; main() then exits quitting.QUIT_EXIT_CODE so the launcher stays quit
            threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
            return {"ok": True}
        if c == "setup_check":       # setup's last page: does everything work?
            return self.setup_check(bool(cmd.get("ask")))
        if c == "connections":       # what they connected in other programs: status | due (what was not looked at) | look (all)
            return self._connections(str(cmd.get("do") or "status"))
        if c == "voice_lesson":      # setup's voice page: start | status | stop | forget
            return self.voice_lesson(str(cmd.get("do") or "status"))
        if c == "first_talk":
            self.events.put(("first_talk", None))
            return {"ok": True}
        if c == "setup_problem":     # setup's key test (novakit/ui/setup_api.py): the mascot turns red and says it once
            msg = str(cmd.get("message") or "")[:160]
            self.problem("setup", msg, speak=bool(cmd.get("speak")) and bool(msg))
            return {"ok": True}
        # Settings > Voice and Shortcuts (speech.*, voice.*, hotkeys.*): helpers the window can call.
        if c == "test_voice":
            return {"ok": True, "message": self.test_reply(cmd.get("text"))}
        if c == "list_microphones":
            return {"ok": True, "inputs": audio_io.list_inputs(), "in_use": self.audio.input_device,
                    "note": (f"{self.mic_turn.app} has the microphone now, so mine is closed." if self.mic_turn.app
                             else self.audio.microphone_note())}
        if c == "record_shortcut":
            hk = (self.brain.settings.get().get("hotkeys") or {})
            return {"ok": True, **hotkeys.record(cmd.get("key_code"), int(cmd.get("flags") or 0), cmd.get("js"),
                                                 str(cmd.get("slot") or "talk"), hk)}
        if c == "speech_engines":
            return {"ok": True, "engines": speech_engines.catalog(), "in_use": self.ears.name}
        if c == "install_speech_model":
            spec = str(cmd.get("engine") or "")

            def work():
                try:
                    speech_engines.install(spec)
                    notify("Nova", f"The {spec} speech model is ready.")
                except Exception as e:
                    notify("Nova", getattr(e, "message", f"Could not download {spec}."))
            threading.Thread(target=work, daemon=True).start()
            return {"ok": True, "message": f"Downloading {spec}."}
        return {"ok": False, "error": f"Unknown command {c}."}
    def own_pids(self) -> set[int]:
        return {os.getpid(), getattr(self, "audio", None) and self.audio.helper_pid() or 0}

    def other_listener(self) -> str:
        """Another app the user may be talking to instead of Nova: one that records from the microphone now (a dictation, a
        call, a recorder), or "". Not one that records because Nova started it, nor one the user told Nova to ignore: it may
        hold the microphone all day."""
        turn = getattr(self, "mic_turn", None)
        started = {a.lower() for a in turn.started} if turn else set()
        return mic_users.elsewhere(self.own_pids(), {*meetings_settings.config(self._settings())["ignore_apps"], *started})

    def mic_app(self) -> str:
        """The app that has the microphone now, whoever started it, or ""."""
        return self.other_listener() or mic_users.elsewhere(self.own_pids(), meetings_settings.config(self._settings())["ignore_apps"])

    def in_quiet_hours(self) -> bool:
        if self.quiet_for_call() or self.held_back() or self.other_listener():
            return True     # nothing Nova says on its own is spoken over a call, into a dictation, or when told to be quiet or sleep
        return self.quiet_hours_now()

    def quiet_hours_now(self) -> bool:
        """The clock is inside the quiet hours the user set."""
        try:
            a, b = self.brain.settings.get().get("quiet_hours") or [None, None]
            if not (a and b):
                return False
            now = datetime.now().strftime("%H:%M")
            return (a <= now < b) if a < b else (now >= a or now < b)
        except Exception:
            return False
    def _publish_state(self, state):
        """Window and menu bar follow the mascot's state."""
        self.ui_state = state
        if getattr(self, "wiring", None):
            self.wiring.state(state)            # "acting" shows the companion's stop pill
        if getattr(self, "ui", None):
            self.ui.publish("state", {"state": state, "mode": self._mode_name()})
        if ui_control and getattr(self, "menubar", None):
            threading.Thread(target=ui_control.send, daemon=True, args=(
                {"cmd": "state", "state": state, "listening": not self.paused, "mode": self._mode_name()},
                ui_control.menubar_socket_path(), 0.5)).start()
    def _mode_name(self) -> str:
        lm = getattr(self, "listen_mode", None)
        try:
            return lm.mode if lm is not None else listen_mode.PASSIVE
        except Exception:
            return listen_mode.PASSIVE

    def _catch_up_reflection(self):
        try:
            reflect.reflect_pending(self.brain.store, self.brain.memory, self.brain.skills,
                                    lambda: self.keys.client, settings=self.brain.settings)
        except Exception as e:
            log(f"  (catch-up reflection failed: {type(e).__name__})")
    def deliver(self, notice: dict):
        """Called by the proactive engine. Speak only urgent things (its suggestion), else notify."""
        for a in (notice.get("meta") or {}).get("approvals") or []:
            if a.get("action") == "send_draft" and a.get("draft_id"):
                # Sending still needs a fresh yes from the user after this notice.
                self.brain.pending_drafts[a["draft_id"]] = self.brain.user_turns
        channel = notice.get("suggested_channel") or "notify"
        if channel == "speak" and not self.busy:
            self.events.put(("notice", notice))
            return "speak"
        notify(f"Nova: {notice.get('title') or 'Update'}", (notice.get("body") or "")[:240])
        self.overlay.caption((notice.get("title") or "")[:60])
        self.pending_notices.append(notice)
        return "notify"
    def on_notice(self, notice):
        spoken = notice.get("spoken") or notice.get("body") or ""
        if not spoken:
            return
        if self.held_back():                  # told to sleep or be quiet: shown, kept for when they talk again
            notify(f"Nova: {notice.get('title') or 'Update'}", (notice.get("body") or spoken)[:240])
            self.overlay.caption((notice.get("title") or spoken)[:60])
            self.pending_notices.append(notice)
            return
        log(f"  [notice] {spoken}")
        self.overlay.state("speaking")
        self._say(spoken)
        self.brain.history.append({"role": "user", "content": [{"type": "text", "text":
                                   f"[notice] (you said this on your own) {notice.get('title')}: {notice.get('body')}"}]})
        self.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": spoken}]})
        self.brain.archive("event", f"[notice] {spoken}", {"notice_id": notice.get("id")})
        self.after_own_words()
