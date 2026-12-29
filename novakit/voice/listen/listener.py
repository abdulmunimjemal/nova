"""The Listener: microphone frames in, one finished utterance out (end of speech, the early transcript, push to talk,
barge-in), on its own thread. MIC_RATE and FRAME are the audio helper's rate and frame size."""

import math
import queue
import threading
import time
from collections import deque
import numpy as np
from novakit.voice.listen.audio_io import AudioIO
from novakit.core.log import log
from novakit.voice.listen import utterance
from novakit.voice.listen import vad


MIC_RATE, FRAME = 16000, 512           # 32 ms frames from the audio helper


# ---------------------------------------------------------------- listening
class Listener(threading.Thread):
    """Voice activity detection on the echo-cancelled mic. Runs off the main thread, no MLX here.

    Ported from Freefall (audio/vad.py, early.py, voice.py, novakit/voice/listen/utterance.py):
    - push to talk: ptt_down() opens an utterance at once (no voice needed), ptt_up() ends it; a press with
      nothing loud enough in it is dropped without transcribing;
    - end of speech over a steady hum: 750 ms of steady sound well under the speech ends it (vad.NoiseEscape),
      and the hum then counts as the room;
    - soft last word: an early transcript started in the pause is dropped if any sound above the room follows;
    - partials: while the user talks, what they said so far is transcribed every second (on_partial), so Nova can
      act before the sentence ends."""

    PTT_TAIL = 3                      # frames (~100 ms) kept after the talk keys go up: the last syllable

    def __init__(self, audio: AudioIO, events: queue.Queue, overlay, silence_s: float):
        super().__init__(daemon=True)
        self.audio, self.events, self.overlay = audio, events, overlay
        self.set_end_of_speech(silence_s)
        self.on_barge_in = None
        self.on_speech_start = None     # read the screen while the user is still talking
        self.early = None               # transcribe(audio) -> text: started at the first short pause
        self.turn = None                # turn(text) -> the silence (ms) that ends this sentence, or None: the usual one
        self.partial = None             # transcribe(audio) -> text or None (None: the speech model is busy)
        self.learn = None               # callback(audio): while set, what is said is learned from and goes nowhere else
        self.on_partial = None          # callback(text): what the user has said so far, about every second
        self.partial_every_s = 1.0      # Freefall's partial_every_s
        self.partial_awake_s = 0.5      # in a conversation: Nova works while the user talks (novakit/app/ahead.py)
        self.awake = lambda: False
        self.in_speech = False
        self.busy = lambda: False      # True while Nova is thinking or talking
        self.side = None               # speech that ends while Nova works goes here (duplex)
        self.show_level = False
        self.escape = vad.NoiseEscape(frame_ms=FRAME / MIC_RATE * 1000)
        self.hum = vad.HumFloor()
        self._ptt_req = False           # the talk keys are held (set from the hotkey thread)
        self._ptt_drop = False          # push to talk was cancelled (a key combination): its utterance is dropped
        self.ptt_active = False
        self._utt = 0                   # utterance counter: a partial from an older utterance is dropped
        self._partial_running = False
        self._suspended, self._idle = threading.Event(), threading.Event()
        self.threshold = self._calibrate()
        self.barge_threshold = self._barge_from(self.threshold)

    def set_end_of_speech(self, silence_s: float, early_s: float | None = None):
        """Freefall's numbers (audio/vad.py, audio/early.py): the utterance ends after 500 ms of silence (shorter
        cut off words said after a short pause), and the early transcript starts after 250 ms of quiet, so the
        text is usually ready the moment the 500 ms are up. Rounded up to whole 32 ms frames: never shorter.
        early_s None: half the end silence (Freefall's ratio, 250 of 500)."""
        if early_s is None:
            early_s = float(silence_s) / 2
        self.silence_frames = max(2, math.ceil(float(silence_s) * MIC_RATE / FRAME))
        self.early_frames = max(2, min(self.silence_frames - 1, math.ceil(float(early_s) * MIC_RATE / FRAME)))

    # live mode borrows the microphone (Nova.run_live)
    def suspend(self):
        """Stop reading the microphone until resume(); returns once the loop has let go (at most 1 s)."""
        self._suspended.set()
        self._idle.wait(1.0)

    def resume(self):
        try:
            self.audio.drain_mic()            # what the live session left behind is not a new utterance
        except Exception:
            pass
        self._suspended.clear()

    # push to talk (called from the hotkey thread)
    def ptt_down(self):
        self._ptt_drop = False
        self._ptt_req = True

    def ptt_up(self):
        self._ptt_req = False

    @property
    def talk_key(self) -> bool:
        """The talk key is held, or its last words are still being taken in."""
        return self._ptt_req or self.ptt_active

    def ptt_cancel(self):
        """The talk key turned out to be part of a key combination: end push to talk and drop what it heard."""
        self._ptt_drop = True
        self._ptt_req = False

    @property
    def utt(self) -> int:
        """The number of the utterance being heard (the last one's, plus one, between two)."""
        return self._utt

    @property
    def end_on_hum_ms(self) -> int:
        return self.escape.escape_ms

    @end_on_hum_ms.setter
    def end_on_hum_ms(self, ms):
        self.escape.escape_ms = int(ms or 0)

    @staticmethod
    def _barge_from(th):
        """Echo cancellation leaves at most ~0.004 of Nova's own voice, so a modest fixed floor
        catches the user quickly without Nova interrupting itself."""
        return max(0.012, min(th * 1.5, 0.03))

    def _calibrate(self):
        """Quiet-room level from a low percentile, so talking during startup cannot inflate it."""
        self.audio.drain_mic()
        levels = []
        while len(levels) < 30:
            if getattr(self.audio, "closed", False):           # another app has the microphone: a quiet room until it is heard
                levels = [0.002] * 30
                break
            try:
                f = self.audio.mic.get(timeout=0.5)
            except queue.Empty:
                continue
            levels.append(float(np.sqrt(np.mean(f ** 2))))
        self.noise_window = deque(levels, maxlen=300)         # about 10 s of frames
        self.room = float(np.median(levels))
        th = self._threshold_from(levels)
        log(f"Mic noise floor {np.percentile(levels, 10):.4f}, speech threshold {th:.4f}")
        return th

    @staticmethod
    def _threshold_from(levels):
        noise = float(np.percentile(levels, 10))
        return min(max(noise * 3.5, 0.006), 0.03)

    def _start_partial(self, frames):
        """Transcribe the utterance so far in the background (skipped while the speech model is busy)."""
        if self._partial_running or self.learn or not (self.partial and self.on_partial):
            return
        self._partial_running, utt, snap = True, self._utt, np.concatenate(frames)

        def work():
            try:
                text = self.partial(snap)
                if text and utt == self._utt:
                    self.on_partial(text, snap)
            except Exception:
                pass
            finally:
                self._partial_running = False
        threading.Thread(target=work, daemon=True).start()

    def run(self):
        u = _Heard()
        last_level = 0.0
        while True:
            if self._mic_elsewhere(u):
                continue
            self._idle.clear()
            try:
                f = self.audio.mic.get(timeout=0.5)
            except queue.Empty:
                continue
            self.last_frame = time.time()
            lvl = float(np.sqrt(np.mean(f ** 2)))
            ldb = vad.db(lvl)
            if self.show_level and time.time() - last_level > 0.033:
                self.overlay.level(min(1.0, lvl * 25))
                last_level = time.time()
            speaking = self.audio.speaking
            th = self.hum.threshold(self.threshold)
            if not u.in_speech and not speaking:
                self._follow_room(lvl, ldb)
            if not u.in_speech:
                self._wait_for_speech(u, f, lvl, th, speaking)
                continue
            keep_spec = self._hear_on(u, f, lvl, ldb, th)
            if keep_spec is not None:
                self._end_utterance(u, keep_spec)

    def _mic_elsewhere(self, u: "_Heard") -> bool:
        """Another app or live mode has the microphone: forget the utterance in progress and wait."""
        away = getattr(self.audio, "closed", False)
        if not (away or self._suspended.is_set()):
            return False
        if away:
            self.audio.drain_mic()
        else:
            self._idle.set()
        u.forget()
        self.in_speech = self.ptt_active = False
        self.last_frame = time.time()     # not a dead microphone: somebody else has it
        time.sleep(0.05)
        return True

    def _follow_room(self, lvl: float, ldb: float) -> None:
        """Between utterances the thresholds follow the room: every ~5 s from the last ~10 s of quiet."""
        self.noise_window.append(lvl)
        self.hum.follow(ldb)
        self._frames_since_adapt = getattr(self, "_frames_since_adapt", 0) + 1
        if self._frames_since_adapt >= 150:
            self._frames_since_adapt = 0
            self.threshold = self._threshold_from(self.noise_window)
            self.barge_threshold = self._barge_from(self.threshold)
            self.room = float(np.median(self.noise_window))

    def _wait_for_speech(self, u: "_Heard", f, lvl: float, th: float, speaking: bool) -> None:
        """Not in an utterance: keep the pre-roll, and start one on the talk keys or on enough loud frames."""
        u.preroll.append(f)
        if self._ptt_req and not u.ptt:
            start, u.ptt = True, True               # the talk keys went down: listen now
        else:
            t, need = (max(self.barge_threshold, th), 5) if speaking else (th, 3)
            u.voiced = u.voiced + 1 if lvl > t else 0
            start = u.voiced >= need
        if not start:
            return
        u.in_speech, u.frames, u.quiet, u.soft_quiet, u.tail = True, list(u.preroll), 0, 0, 0
        self.in_speech, self.ptt_active = True, u.ptt
        u.last_partial = len(u.frames)
        self.escape.reset(max(vad.db(float(np.sqrt(np.mean(p ** 2)))) for p in u.frames))
        u.barge = speaking or self.busy()
        if self.on_speech_start and not speaking and not self.learn:
            self.on_speech_start()
        if u.barge and self.on_barge_in:
            self.on_barge_in()

    def _early_transcript(self, frames: list) -> dict:
        """Transcribe what we have now, in the background; the result is kept if the pause is the end."""
        spec = {"done": threading.Event(), "text": None}
        snap = np.concatenate(frames)

        def work(sp=spec, a=snap):
            try:
                sp["text"] = self.early(a)
            except Exception:
                sp["text"] = None
            finally:
                sp["done"].set()
            if self.turn and sp["text"]:
                sp["end_ms"] = self.turn(sp["text"])
        threading.Thread(target=work, daemon=True).start()
        return spec

    def _hear_on(self, u: "_Heard", f, lvl: float, ldb: float, th: float) -> bool | None:
        """One more frame of an utterance. None: it goes on. Otherwise it is over: whether the early transcript
        may be used for it."""
        u.frames.append(f)
        if self._ptt_req and not u.ptt:                 # talk keys pressed mid-utterance: they end it now
            u.ptt = self.ptt_active = True
        loud = lvl > th
        if loud:
            u.quiet = 0
        else:
            u.quiet += 1
        # Soft last word: after the pause has started an early transcript, any sound above the room
        # (not only voice) means the user is still talking; the pause itself is timed on that same quiet.
        if loud or vad.soft_sound(lvl, self.room):
            u.soft_quiet, u.spec = 0, None
        else:
            u.soft_quiet += 1
        escaped = (not u.ptt) and self.escape.feed(ldb, loud)
        if escaped:
            self.hum.raise_to(self.escape.hi)         # that steady sound is the room now
            log(f"  (speech ended over a steady sound at {self.escape.hi:.0f} dBFS)")
        # A short pause: transcribe what we have now, so the text is ready when the pause turns
        # out to be the end. Trailing silence adds no words, so it stays valid if no speech follows.
        if u.soft_quiet == self.early_frames and self.early and u.spec is None and not self.learn:
            u.spec = self._early_transcript(u.frames)
        every = self.partial_awake_s if self.awake() else self.partial_every_s
        if u.quiet == 0 and len(u.frames) - u.last_partial >= every * MIC_RATE / FRAME:
            u.last_partial = len(u.frames)
            self._start_partial(u.frames)
        too_long = len(u.frames) * FRAME > 120 * MIC_RATE
        if u.ptt:
            if self._ptt_req and not too_long:
                return None
            u.tail += 1
            if u.tail < self.PTT_TAIL and not too_long:
                return None
            return u.spec is not None and not too_long
        end_ms = (u.spec or {}).get("end_ms")       # a model judged whether they are done (decide/turn.py)
        need = math.ceil(end_ms / 1000 * MIC_RATE / FRAME) if end_ms else self.silence_frames
        if u.quiet >= need or escaped or too_long:
            return u.quiet >= need
        return None

    def _end_utterance(self, u: "_Heard", keep_spec: bool) -> None:
        """The utterance is over: hand the audio on (or drop it when push to talk was cancelled or silent)."""
        audio = np.concatenate(u.frames)
        out_spec = u.spec if keep_spec else None
        if out_spec is None:                          # no early transcript: the reader transcribes the audio
            out_spec = {"done": threading.Event(), "text": None}
            out_spec["done"].set()
        out_spec["utt"] = self._utt
        now = time.time()                             # when it was said: the call transcript puts lines in order
        out_spec["said"] = (now - len(audio) / MIC_RATE, now - u.quiet * FRAME / MIC_RATE)
        self._utt += 1
        u.spec = None
        u.in_speech, u.voiced = False, 0
        self.in_speech = self.ptt_active = False
        u.preroll.clear()
        if u.ptt:
            u.ptt = False
            if self._ptt_drop:
                self._ptt_drop = False
                log("  (push to talk cancelled: another key was pressed with the talk key)")
                return
            if not utterance.heard_speech(audio, MIC_RATE):
                log("  (push to talk: nothing heard)")
                return
            out_spec["ptt"] = True
        if self.learn:
            self.learn(audio)
            return
        q = self.side if (self.side is not None and self.busy()) else self.events
        q.put(("speech", audio, u.barge, out_spec))


class _Heard:
    """What the listener holds about the utterance it is hearing (or about to hear)."""

    def __init__(self):
        self.preroll: deque = deque(maxlen=10)
        self.voiced = 0
        self.in_speech = False
        self.quiet = 0
        self.soft_quiet = 0
        self.frames: list = []
        self.barge = False
        self.spec: dict | None = None
        self.ptt = False
        self.tail = 0
        self.last_partial = 0

    def forget(self) -> None:
        """Drop what was heard so far (the microphone went to someone else)."""
        self.in_speech, self.voiced, self.frames, self.spec = False, 0, [], None
        self.ptt, self.quiet, self.soft_quiet = False, 0, 0
        self.preroll.clear()
