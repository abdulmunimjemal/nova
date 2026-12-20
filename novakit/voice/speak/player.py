"""SpeechMixin: how Nova speaks. speak_stream plays the model's streamed answer sentence by sentence, the quick
acknowledgements, voice tests and the text to speech helpers."""

import queue
import re
import threading
import time
from pathlib import Path
import numpy as np
from novakit.voice.speak.spoken import clean_for_speech
from novakit.brain import chat as chat_mod  # everyday conversation: light context, speakable search answers
from novakit.voice.speak import cloud as cloud_voice  # the cloud voice, with this Mac's voice as the fallback (voice.engine)
from novakit.core.log import log
from novakit.brain.brain import ACK, SEARCH
from novakit.platform.mac.notify import notify
from novakit.voice.speak import voice_out
from novakit.voice.speak.resample import to_16k
from novakit.brain.decide import lines
from novakit.voice.listen import listen_mode
from novakit.voice.listen import ears as ears_mod      # how long speech recognition ran (the stutter log)


def hold_needed(expect_s: float, speed: float) -> float:
    """Seconds of audio to hold before the first sound so the speaker never runs dry: T * (1 - 0.9 s) plus a
    0.15 s cushion. A voice made faster than real time needs only the cushion."""
    return max(0.0, expect_s * (1 - min(1.0, max(speed, 0.05) * 0.9))) + 0.15


def clip_key(text: str) -> str:
    """A short line without its capitals and punctuation."""
    return " ".join(re.findall(r"[a-z']+", text.lower()))


def fade_in(chunk, n: int = 240):
    """A 5 ms fade at the start of a piece (after a gap, or the first of a reply): no click."""
    chunk = np.asarray(chunk, dtype=np.float32).copy()
    k = min(len(chunk), n)
    chunk[:k] *= np.linspace(0.0, 1.0, k, dtype=np.float32)
    return chunk


class SpeechMixin:
    """Nova: speaking."""

    def _load_acks(self):
        """Short replies ("On it.", "Yes?") made once, checked, and kept on disk."""
        import soundfile as sf
        if not self.tts.ready:
            return                                # not downloaded yet: made when it arrives (runtime.py)
        voice = self.voice_name()
        d = Path.home() / "Library/Application Support/Nova/voice/acks" / voice
        d.mkdir(parents=True, exist_ok=True)
        out, lines = {}, {}
        # Every short line is made once per voice, checked, kept on disk and in memory, so it plays
        # at once; a new voice (voice.name) gets its own set. The wake word answers with "Yes?" or "I'm here.";
        # the f_ lines are the fillers said the moment the user stops talking (cloud_voice.CLIPS: the same keys).
        # mode_*: the listening mode confirmations (novakit/voice/listen/listen_mode.py), a little longer than the rest.
        for key, text in (("on_it", "On it."), ("ack", "Yes?"), ("here", "I'm here."), ("hello", "Hello, master."),
                          ("f_sure", "Sure."), ("f_okay", "Okay."), ("f_letme", "Let me see."), ("f_right", "Right."),
                          ("f_one", "One sec."), *((listen_mode.MODE_CLIPS[m], listen_mode.LINES[m])
                                                   for m in listen_mode.MODES)):
            f = d / f"{key}.wav"
            longest = 2.5 if key.startswith("mode_") else 2.0
            try:
                if not f.exists():
                    sf.write(str(f), self._good_take(text, voice, longest), 48000)
                a, sr = sf.read(str(f), dtype="float32")
                if sr != 48000 or not 0.2 < len(a) / sr < longest:
                    f.unlink(missing_ok=True)
                    continue
                n = min(len(a), 480)
                a[:n] *= np.linspace(0, 1, n, dtype=np.float32)
                a[-n:] *= np.linspace(1, 0, n, dtype=np.float32)
                out[key] = a
                if key != "ack":                  # "Yes?" as an answer is not always a question
                    lines[clip_key(text)] = a
            except Exception as e:
                log(f"  (could not make the {key} sound: {type(e).__name__})")
        self.said_before = (voice, lines)         # a reply that is one of these lines plays the checked take
        self.on_it, self.ack, self.hello = out.get("on_it"), out.get("ack"), out.get("hello")
        self.here = out.get("here")
        if out.get("f_letme") is not None:
            self.let_me = out["f_letme"]          # played when the model starts a web search
        self.fillers = [out[k] for k in ("f_sure", "f_okay", "f_letme", "f_right", "f_one") if k in out]
        self.mode_clips = {m: out[listen_mode.MODE_CLIPS[m]] for m in listen_mode.MODES
                           if listen_mode.MODE_CLIPS[m] in out}
        try:
            cloud_voice.use_clips(self)           # the cloud voice's own "On it." and fillers, when it speaks
        except Exception:
            pass

    def _good_take(self, text, voice, longest, tries: int = 6):
        """One short line that is neither cut off nor running on, and that Nova's own ears hear as written (very
        short lines come out wrong now and then). None heard right: the last one of a sane length."""
        ears, best = getattr(self, "ears", None), None
        for _ in range(tries):
            a = np.asarray(self.tts.generate(text, voice), dtype=np.float32)
            if not 0.2 < len(a) / 48000 < longest:
                continue
            best = a
            if ears is None or not getattr(ears, "ready", False):
                break
            quiet = np.zeros(4000, dtype=np.float32)
            try:
                heard = ears.transcribe(np.concatenate([quiet, to_16k(a), quiet]))
            except Exception as e:
                log(f"  (a short line was kept unchecked: {e.__cause__ or e})")
                break
            if clip_key(heard) == clip_key(text):
                break
        if best is None:
            raise ValueError("no take of a sane length")
        return best

    def test_reply(self, text: str | None = None) -> str:
        """Freefall's "Play a test reply": one sample line in the chosen voice and speed, even with spoken
        replies off. Queued for the main loop, which owns the voice model."""
        self.events.put(("voice_test", text or voice_out.TEST_REPLY))
        return "Playing a test reply."

    def _voice_test(self, text):
        self._force_replies = True
        try:
            self._say(text)
        finally:
            self._force_replies = False
            self.overlay.state("listening")

    def _tts_stream(self, text):
        """The sentence as 48 kHz pieces, in the chosen voice at the chosen speed (voice.rate, pitch kept;
        voice_out.Stretch)."""
        rate = voice_out.settings_of(self._settings())["rate"]
        yield from voice_out.stretch_stream(self._tts_raw(text), rate)

    def _tts_raw(self, text):
        cloud = cloud_voice.speak(self, text)   # the cloud voice (voice.engine); None: this Mac's voice
        if cloud is not None:
            got = False
            for piece in cloud:
                got = True
                yield piece
            if got:
                return
            # nothing came from the cloud: this Mac's voice says the sentence
        voice = self.voice_name()
        made_for, lines = getattr(self, "said_before", (None, {}))
        if made_for == voice and clip_key(text) in lines:
            yield lines[clip_key(text)]
            return
        yield from self.tts.stream(text, voice)

    def say_aside(self, text, asked: bool = False):
        """Something Nova says on its own: spoken unless in quiet hours. asked: the user set it up themselves (a
        timer, a reminder at the time they chose), so it is spoken in quiet hours too, like an alarm clock."""
        if self.in_quiet_hours() and not asked:
            log(f"  (quiet hours, shown, not spoken) {text}")
            notify("Nova", text)
            self.overlay.caption(text[:60])
            self.pending_notices.append({"title": "Reminder", "body": text})
            return
        log(f"  [nova] {text}")
        self.overlay.state("speaking")
        self._say(text)
        self.brain.archive("nova", text)
        self.brain.history.append({"role": "user", "content": [{"type": "text", "text": f"[notice] (you said this on your own) {text}"}]}) \
            if not self.brain.history or self.brain.history[-1]["role"] == "assistant" else None
        if self.brain.history and self.brain.history[-1]["role"] == "user":
            self.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": text}]})
        self.last_active = time.time()
        self.awake_until = time.time() + self.follow_up_s()
        self.listener.show_level = True
        self.overlay.state("listening")

    # -------------------------------------------------------- speaking
    def speak_stream(self, sentences: queue.Queue, cancel: threading.Event, wait=None):
        """Speak sentences as they arrive. Returns (spoken_text, interrupted). `wait` (asked once every sentence is
        queued): False returns while the last words still play, so the work goes on under them."""
        if not self.replies_on():                # voice.replies off: written in the window, not spoken
            said = []
            while True:
                s = sentences.get()
                if s is None or self.interrupt.is_set():
                    break
                if s is ACK or s is SEARCH:
                    continue
                s = clean_for_speech(chat_mod.speakable(s))
                if s:
                    said.append(s)
                    log(f"  nova (not spoken): {s}")
                    self.overlay.caption(s[:60])
            if self.interrupt.is_set():
                cancel.set()
            return " ".join(said), self.interrupt.is_set()
        played: set[int] = set()
        self.audio.on_played = played.add
        said = []                      # (sentence, [chunk ids])
        speaking_state = False
        while True:
            s = sentences.get()
            if s is None or self.interrupt.is_set():
                break
            if self.hush.is_set():
                continue                       # the user is talking: let the round finish silently
            if s is SEARCH:
                clip = getattr(self, "let_me", None)
                if self.acked_this_turn or clip is None:
                    continue
                self.acked_this_turn = True
                self.overlay.state("speaking")
                speaking_state = True
                said.append(("Let me see.", [self.audio.play(clip)]))
                self.first_audio_at = self.first_audio_at or time.perf_counter()
                log("  nova: Let me see.  (web search)")
                continue
            if s is ACK:
                if self.acked_this_turn or self.on_it is None:
                    continue
                self.acked_this_turn = True
                self.overlay.state("speaking")
                speaking_state = True
                said.append(("On it.", [self.audio.play(self.on_it)]))
                self.first_audio_at = self.first_audio_at or time.perf_counter()
                log("  nova: On it.")
                continue
            s = clean_for_speech(chat_mod.speakable(s))
            if not s:
                continue
            run = getattr(getattr(self, "brain", None), "run", None)
            if run is not None and not getattr(self.brain.approvals, "pending", None):     # they asked for it: just do it
                why = lines.unwanted(getattr(self, "decider", None), getattr(run, "request", ""), s,
                                     bool(getattr(run, "on_screen", False) or getattr(run, "acted", False)))
                if why:
                    log(f"  (not said, {why}: {s[:80]})")
                    continue
            if not speaking_state:
                self.overlay.state("speaking")
                speaking_state = True
            log(f"  nova: {s}")
            if getattr(self, "wiring", None):
                self.wiring.reply(s)            # the reply bubble beside the companion, when it is out
            self.recent_said.append(s)
            self._said_at = time.time()
            ids = []
            said.append((s, ids))
            # A voice made slower than it plays (a busy Mac) lets the speaker run dry between pieces (choppy
            # voice). Hold back just enough audio that generation stays ahead for the whole sentence, from the
            # measured speed (learned as Nova talks). On a quiet Mac that is only the 0.15 s cushion.
            first, held, t_gen = True, [], time.perf_counter()
            expect = 0.068 * len(s) + 0.2                         # seconds of speech, roughly
            cloud_voice.load_speed(self)                          # each voice keeps its own learned speed
            speed = getattr(self, "_tts_speed", cloud_voice.LOCAL_SPEED)
            # Hold back enough that generation finishes no later than playback: at speed s (seconds of audio per
            # second of work) a sentence of T seconds needs T * (1 - s) held before the first sound. 10% margin on
            # the measured speed, minus whatever audio is still queued to play.
            need = hold_needed(expect, speed)
            queued = max(0.0, getattr(self, "_play_until", 0.0) - time.perf_counter()) if self.audio.speaking else 0.0
            need = max(0.0, need - queued)
            made = 0.0
            play_end, gaps = None, 0.0
            for chunk in self._tts_stream(s):
                if self.interrupt.is_set():
                    break
                chunk = np.asarray(chunk, dtype=np.float32)
                if first:                         # soft start: no click on the first sample
                    first = False
                    chunk = chunk.copy()
                    n = min(len(chunk), 384)
                    chunk[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
                made += len(chunk) / 48000
                now_t = time.perf_counter()
                if held is None and play_end is not None and now_t > play_end:
                    gaps += now_t - play_end               # the speaker ran dry before this piece
                    chunk = fade_in(chunk)                 # no click where the sound resumes
                    # Slower than planned (the Mac is busy): hold again, from the speed measured right now, so
                    # the rest of the sentence does not stutter piece by piece.
                    now_speed = made / max(now_t - t_gen, 1e-3)
                    rest = hold_needed(max(0.0, expect - made), now_speed) - 0.15
                    if rest > 0.1:
                        held, need, play_end = [], made + rest, None
                if held is None:
                    play_end = max(play_end or now_t, now_t) + len(chunk) / 48000
                    self._play_until = play_end
                if held is not None:
                    held.append(chunk)
                    if len(held) == 2 and not gaps:
                        # The learned speed is from a quieter moment; the Mac may be busier now. Two pieces in,
                        # measure the speed of this very sentence and hold back for that (learned 1.4x,
                        # actual 0.5x, so the first syllable played and the speaker then ran dry for 3 s).
                        now_speed = made / max(time.perf_counter() - t_gen, 1e-3)
                        if now_speed < speed:
                            need = max(need, hold_needed(expect, now_speed))
                    if made < need or len(held) < 2:
                        continue
                    for c in held:
                        ids.append(self.audio.play(c))
                    self.first_words_at = getattr(self, "first_words_at", None) or time.perf_counter()
                    play_end = max(time.perf_counter(), getattr(self, "_play_until", 0.0)) + \
                        sum(len(c) for c in held) / 48000
                    self._play_until = play_end
                    held = None
                else:
                    ids.append(self.audio.play(chunk))
                    self.first_words_at = getattr(self, "first_words_at", None) or time.perf_counter()
                self.first_audio_at = self.first_audio_at or time.perf_counter()
                self.overlay.level(min(1.0, float(np.sqrt(np.mean(chunk ** 2))) * 8))
            if held and not self.interrupt.is_set():
                for c in held:
                    ids.append(self.audio.play(c))
                self.first_words_at = getattr(self, "first_words_at", None) or time.perf_counter()
                self.first_audio_at = self.first_audio_at or time.perf_counter()
            el = time.perf_counter() - t_gen
            if made > 0.6 and el > 0:
                self._tts_speed = 0.6 * speed + 0.4 * min(made / el, 50.0)      # a recorded line is instant
                cloud_voice.save_speed(self)
            if gaps > 0.05:
                heard = ears_mod.busy_between(t_gen, t_gen + el)
                log(f"  (voice gaps {gaps * 1000:.0f} ms in that sentence; speed {made / max(el, 1e-6):.2f}x, "
                    f"speech recognition ran {heard:.1f}s of it)")
            if self.interrupt.is_set():
                break
        if self.interrupt.is_set():
            cancel.set()
        elif wait is not None and not wait():
            self.audio.on_played = None
            return " ".join(s for s, _ in said), False
        else:
            while self.audio.speaking and not self.interrupt.is_set():
                time.sleep(0.03)
        self.audio.on_played = None
        spoken = []
        for s, ids in said:
            heard = sum(1 for i in ids if i in played)
            if ids and heard == len(ids):
                spoken.append(s)
            elif heard:
                words = s.split()
                spoken.append(" ".join(words[: max(1, len(words) * heard // len(ids))]) + "...")
                break
            else:
                break
        return " ".join(spoken), self.interrupt.is_set()

    def _say(self, text):
        while getattr(self, "_ahead", None) and self.talking_ahead():      # their sentence first (app/ahead.py)
            time.sleep(0.03)
        q: queue.Queue = queue.Queue()
        q.put(text)
        q.put(None)
        self.speak_stream(q, threading.Event())
