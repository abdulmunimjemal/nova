"""TranscribeMixin: speech to text for a finished utterance and the early (partial) transcript."""

import time
from novakit.brain.decide import stop_word
from novakit.brain.decide import turn as turn_mod
from novakit.core.log import log
from novakit.voice.listen import own_voice
from novakit.voice.listen.wake import wake_match


class TranscribeMixin:
    """Nova: speech to text."""

    # -------------------------------------------------------- hearing (speech.*)
    def _transcribe(self, audio):
        """Speech to text. Raises speech_engines.SpeechError with a sentence for the user when it fails."""
        with self._ears_lock:                 # the speech model runs one utterance at a time
            return self.ears.transcribe(audio)

    def _transcribe_partial(self, audio):
        """A partial transcript while the user is still talking; None when partials are off or the speech model
        is busy (a partial never delays the final transcript)."""
        try:
            if not (self._settings().get().get("speech") or {}).get("partials", True):
                return None
        except Exception:
            pass
        if not self._ears_lock.acquire(blocking=False):
            return None
        try:
            return self.ears.transcribe(audio)
        except Exception as e:
            if not getattr(self, "_partial_failed", False):       # once: it would repeat several times a sentence
                self._partial_failed = True
                log(f"  (no early transcript, so no stop word before a sentence ends: {e.__cause__ or e})")
            return None
        finally:
            self._ears_lock.release()

    def _turn_silence(self, text):
        """The silence (ms) that ends this sentence: shorter when the local model says it is finished, longer when it
        is not. None: the usual one, also after a bare "Hey Nova" (a request often follows it)."""
        sp = self._settings().get().get("speech") or {}
        if sp.get("turn") != "model" or wake_match(text) == "":
            return None
        p = self.decider.turn(wake_match(text) or text)
        if (time.time() < self.awake_until or wake_match(text)) and (p is None or p >= turn_mod.COULD_END_P):
            # the likely request, answered by the time it ends; words that cannot end a sentence ask nothing yet
            self.triage(wake_match(text) or text, awake=time.time() < self.awake_until)
        normal = float(sp.get("end_silence_ms", 500))
        ms = turn_mod.silence_ms(p, normal, sp.get("sure_silence_ms", 200))
        if ms != normal and time.time() < self.awake_until:
            log(f"  (turn: {'finished' if ms < normal else 'going on'}, p={p:.2f}: {ms:.0f} ms of silence ends it)")
        return ms

    def _on_partial(self, text, audio=None):
        """Act before the sentence ends: an order to stop ends Nova's talk or work at once (novakit/brain/decide/orders.py); with
        speech.act_early "work", what the model on this Mac hears as complete begins too (novakit/app/ahead.py). Else just
        a live caption."""
        try:
            text = self.brain.hearing.apply(text)
            mode = str((self._settings().get().get("speech") or {}).get("act_early") or "stop")
        except Exception:
            mode = "stop"
        rest = wake_match(text)
        awake = time.time() < self.awake_until or self.listener.ptt_active or rest is not None
        working = self.busy or self.audio.speaking
        if not awake and not working:
            return                                  # not addressed to Nova: nothing shown, nothing done
        query = (rest if rest is not None else text).strip()
        if self.paused and not (working and stop_word.leads(query)):
            return                                  # paused: only a stop of what still runs
        if awake and query:
            self.overlay.caption(query[-60:])
        if mode == "off" or not query:
            return
        if working and not self.interrupt.is_set():
            mine = own_voice.without_own(query, list(getattr(self, "recent_said", None) or [])[-8:])
            if stop_word.leads(mine):        # the one fixed rule, no model and no wait; a partial only by its first word
                self._halted = self.listener.utt
                self.halt(f"{mine[-80:]} [before you finished]", "stop")
                return
            order = self.order(mine, during=True)
            if order and order.halt and order.sure and self._whole(mine):     # anyone's stop counts
                self._halted = self.listener.utt
                self.halt(f"{mine[-80:]} [before you finished]", order.halt)
                return
        if stop_word.leads(query):
            return                                  # a stop never begins work ahead (a lone "Stop." once quit an app)
        if mode == "work" and awake and self.whose_voice(audio, True)[1] != "other":
            self.begin_ahead(query, named=rest is not None)

    def _whole(self, text) -> bool:
        """These words could be all of the sentence ("stop", not yet "stop the")."""
        p = self.decider.turn(text)
        return p is None or p >= turn_mod.COULD_END_P
