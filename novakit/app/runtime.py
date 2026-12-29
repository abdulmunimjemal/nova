"""The Nova object: wires the five jobs (hear, decide, act, remember, speak) and the shell around them, in the
order Nova starts. Each job lives in its own file and owns its setup; the behaviour lives in the mixins:
app/loop.py, app/conversation.py, app/commands.py, app/transcribe.py, voice/speak/player.py."""

import time
from novakit.app import act, decide, hear, remember, shell, speak
from novakit.app.commands import CommandsMixin
from novakit.app.conversation import ConversationMixin
from novakit.app.first_run import FirstRunMixin
from novakit.app.loop import LoopMixin
from novakit.app.problems import ProblemsMixin
from novakit.app.transcribe import TranscribeMixin
from novakit.voice.speak.player import SpeechMixin


class Nova(hear.HearMixin, speak.SpeakMixin, decide.DecideMixin, act.ActMixin, remember.RememberMixin, shell.ShellMixin,
           LoopMixin, ConversationMixin, CommandsMixin, TranscribeMixin, SpeechMixin, ProblemsMixin, FirstRunMixin):
    def __init__(self, args):
        self.args = args
        self.first_audio_at = None    # speech outside a conversation (a reminder, the brief) reads this too
        self._t0 = time.perf_counter()
        act.setup_overlay(self)
        hear.setup_ears(self)
        act.follow_look(self.overlay, self._settings())     # once the settings exist
        speak.setup_voice(self)
        decide.setup_brain(self)
        act.setup_keyboard_layout(self)           # macOS main thread only
        decide.setup_proactive(self)
        remember.start_reflection(self)
        hear.setup_audio(self)                    # the audio device before the listener that uses it
        speak.set_gain(self)
        shell.setup_problems(self)
        decide.track_problems(self)
        shell.start_clockwork(self)
        hear.setup_listener_hooks(self)
        decide.setup_decider(self)
        hear.setup_turn_state(self)
        remember.setup_gap(self)
        act.start_notices(self)
        remember.setup_jobs(self)
        act.setup_companion(self)
        act.start_scans(self)
        shell.start_ui(self, remember.instrument_history)
        hear.setup_modes_and_meetings(self)
        hear.start_hotkeys_and_watch(self)
        act.ask_accessibility(self)
        hear.setup_voiceid(self)
        # Started last, once the event queue, interrupt and wiring they use exist. Each stays off unless its
        # setting is on (mcp.enabled); the kill switch (Esc twice) runs from launch.
        act.wire_hands(self)
        act.attach_mcp(self)
        shell.log_ready(self)
