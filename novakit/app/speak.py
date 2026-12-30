"""Speak: the voice model, its warm-up and the replies setting. What is said and when: voice/speak/player.py."""

import threading
import time
from novakit.core.log import log
from novakit.speech.gate import Say, SayKind
from novakit.voice.speak import loudness
from novakit.voice.speak import voice_out
from novakit.voice.speak.pocket import PocketVoice


def setup_voice(nova) -> None:
    """The voice, loaded and warm for the first reply."""
    log("Loading voice...")
    nova.tts = PocketVoice()
    list(nova.tts.stream("Ready.", nova.args.voice))     # loaded and warm for the first reply; let go when unused (speech.model_idle_s)
    nova.ack = nova.on_it = nova.hello = None
    nova.fillers = {}
    threading.Thread(target=nova._load_acks, daemon=True).start()
    nova.acked_this_turn = False

def set_gain(nova) -> None:
    """The volume setting (voice.volume) scales what the audio device plays."""
    nova.audio.gain = lambda: loudness.gain((nova._settings().snapshot().get("voice") or {}).get("volume", loudness.FULL))


class SpeakMixin:
    def _welcome_back(self):
        """Hello on coming back, only while Nova is awake and a line of its own may be spoken: asleep, only the wake word
        counts, and no window is opened for it."""
        if self.paused or self.busy or not (self.listening_active() or time.time() < self.awake_until) \
                or self.outbox.quiet_for(Say("", SayKind.CATCH_UP)):
            return
        log("  (welcome back)")
        self.overlay.state("waking")
        self.audio.play(self.hello)
        self.overlay.state("listening")

    def voice_name(self) -> str:
        """The chosen voice (setting voice.name), else the command-line voice."""
        return voice_out.settings_of(self._settings())["name"] or self.args.voice
    def replies_on(self) -> bool:
        if self.quiet_for_call():
            return False                        # in a call: replies are shown, never spoken over it
        return getattr(self, "_force_replies", False) or voice_out.settings_of(self._settings())["replies"]

    def _release_idle_models(self):
        """The local decider and the voice are let go after speech.model_idle_s seconds unused (0: never), unless
        models_in_use(). Speech recognition and voice ID stay: the wake word needs them."""
        idle = float((self._settings().get().get("speech") or {}).get("model_idle_s", 1800))
        if idle > 0 and not self.models_in_use():
            self.decider.release_if_idle(idle, self.models_in_use)
            self.tts.release_if_idle(idle, self.models_in_use)

    def _cmd_test_voice(self, cmd: dict) -> dict:
        return {"ok": True, "message": self.test_reply(cmd.get("text"))}
