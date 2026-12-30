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
from novakit.voice.speak import voice_out
from novakit.voice.speak.lookahead import Lookahead
from novakit.voice.speak.resample import to_16k
from novakit.brain.decide import lines
from novakit.brain.decide import local as local_mod
from novakit.voice.speak import feeling as feeling_mod

from novakit.voice.listen import ears as ears_mod      # how long speech recognition ran (the stutter log)

PLAYED_LATE_S = 3.0      # how late the helper may report the last sound played before Nova stops waiting for it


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



def made_or_skipped(job):
    """The sentence's pieces; a voice that fails on it is logged and the sentence ends with what was made, so one
    failure never ends the reply, or Nova (the look-ahead hands the voice's error to whoever plays the sentence)."""
    try:
        yield from job.pieces()
    except Exception as e:
        log(f"  (the voice failed on a sentence, {type(e).__name__}; going on without it: {job.text[:60]})")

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
        # the f_ lines are the fillers said the moment the user stops talking.
        # mode_*: the listening mode confirmations (novakit/voice/listen/listen_mode.py), a little longer than the rest.
        for key, text in cloud_voice.CLIPS:
            f = d / f"{key}.wav"
            longest = 2.5 if key.startswith("mode_") else 2.0
            try:
                if not f.exists():
                    sf.write(str(f), self._good_take(text, voice, longest), 48000)
                a, sr = sf.read(str(f), dtype="float32")
                if sr != 48000 or not 0.2 < len(a) / sr < longest:
                    f.unlink(missing_ok=True)
                    continue
                out[key] = cloud_voice.fade_edges(a)
                if key != "ack":                  # "Yes?" as an answer is not always a question
                    lines[clip_key(text)] = out[key]
            except Exception as e:
                log(f"  (could not make the {key} sound: {type(e).__name__})")
        self.said_before = (voice, lines)         # a reply that is one of these lines plays the checked take
        self.on_it = self.ack = self.hello = self.here = None
        self.fillers, self.mode_clips = {}, {}
        cloud_voice.put_clips(self, out)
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
        tone = self._feelings().tone(text) if self._voice_feels() else None
        if tone is None:
            yield from voice_out.stretch_stream(self._tts_raw(text), rate)
        else:
            speed, semitones, gain = tone
            yield from voice_out.tone_stream(self._tts_raw(text), rate * speed, semitones, gain)

    def _voice_feels(self) -> bool:
        try:
            return bool((self._settings().get().get("voice") or {}).get("feelings", True))
        except Exception:
            return False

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
        # The next sentences are made while this one plays: an intake thread cleans each sentence as the model
        # writes it and hands it to the look-ahead worker, which makes its audio at once (in order, one at a time).
        ahead = Lookahead(self._tts_stream, self.interrupt.is_set)
        items: queue.Queue = queue.Queue()
        threading.Thread(target=self._intake, args=(sentences, items, ahead, cancel), daemon=True).start()
        try:
            return self._speak_items(items, cancel, wait, played, said)
        finally:
            ahead.close()
            self._feelings().clear()

    def _feelings(self) -> feeling_mod.Feelings:
        """The feeling on the mascot's face while Nova talks (feeling.py)."""
        f = getattr(self, "_feelings_now", None)
        if f is None:
            f = self._feelings_now = feeling_mod.Feelings(
                getattr(self, "decider", None), lambda name: self.overlay.feel(name),
                enabled=lambda: self._settings().get()["mascot"]["feelings"],
                asked=self._last_asked, prio=local_mod.NORMAL)
        return f

    def _last_asked(self) -> str:
        """What the person said last, for reading a line in its place."""
        for m in reversed(list(getattr(getattr(self, "brain", None), "history", None) or [])[-6:]):
            if m.get("role") == "user":
                content = m.get("content")
                texts = [c.get("text", "") for c in content if isinstance(c, dict)] if isinstance(content, list) else [str(content)]
                text = " ".join(t for t in texts if t and not t.startswith("[")).strip()
                if text:
                    return text[:300]
        return ""

    def _log_gap(self):
        """The silence between the end of what was played and the start of the next sentence (0 ms: no gap), and how
        much audio was still queued when this sentence was ready. Every boundary is logged, so the gaps can be
        measured from the log."""
        now = time.perf_counter()
        ahead = getattr(self, "_play_until", 0.0) - now
        log(f"  (speech gap between sentences: {max(0.0, -ahead) * 1000:.0f} ms; "
            f"{max(0.0, ahead):.1f}s was still queued)")

    def _intake(self, sentences, items, ahead, cancel):
        """Sentences from the model, cleaned and judged as they arrive, each one already being made as speech."""
        try:
            self._take_in(sentences, items, ahead, cancel)
        except Exception as e:
            log(f"  (the rest of the reply is not spoken: {type(e).__name__}: {e})")
        finally:
            items.put((None, None))                # the speaking loop waits for this, whatever happened here

    def _take_in(self, sentences, items, ahead, cancel):
        while True:
            try:
                s = sentences.get(timeout=0.1)
            except queue.Empty:
                if self.interrupt.is_set() or cancel.is_set():
                    break
                continue
            if s is None or self.interrupt.is_set():
                break
            if s is ACK or s is SEARCH:
                items.put((s, None))
                continue
            if self.hush.is_set():
                continue                       # the user is talking: let the round finish silently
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
            self._feelings().ask(s)                # asked first: a later line's tone is known before its voice is made
            items.put((s, ahead.submit(s)))

    def _speak_items(self, items, cancel, wait, played, said):
        speaking_state = False
        while True:
            s, job = items.get()
            if s is None or self.interrupt.is_set():
                break
            if self.hush.is_set():
                continue                       # the user is talking: let the round finish silently
            if s is SEARCH or s is ACK:
                clip, text = (getattr(self, "let_me", None), "Let me see.") if s is SEARCH else (self.on_it, "On it.")
                if self.acked_this_turn or clip is None:
                    continue
                self.acked_this_turn = True
                self.overlay.state("speaking")
                speaking_state = True
                said.append((text, [self.audio.play(clip)]))
                self.first_audio_at = self.first_audio_at or time.perf_counter()
                log("  nova: Let me see.  (web search)" if s is SEARCH else "  nova: On it.")
                continue
            if not speaking_state:
                self.overlay.state("speaking")
                speaking_state = True
            ids = self._start_sentence(s, said)
            self._feelings().show(s, max(0.0, getattr(self.audio, "_ends_at", 0.0) - time.perf_counter()))
            made, gaps, t_gen, speed = self._play_pieces(s, job, said, ids)
            if not self.hush.is_set():             # cut off: how much was made says nothing about the voice
                self._note_speed(job, t_gen, made, gaps, speed)
            if self.interrupt.is_set():
                break
        if self.interrupt.is_set():
            cancel.set()
        elif wait is not None and not wait():
            self.audio.on_played = None
            return " ".join(s for s, _ in said), False
        else:
            # Until the queued voice has played; never longer than it lasts (plus PLAYED_LATE_S): a helper that died
            # never reports it, and the main loop must not wait forever (it hung a whole night that way).
            until = max(time.perf_counter(), getattr(self.audio, "_ends_at", 0.0)) + PLAYED_LATE_S
            while self.audio.speaking and not self.interrupt.is_set() and time.perf_counter() < until:
                time.sleep(0.03)
        self.audio.on_played = None
        return self._spoken_text(said, played), self.interrupt.is_set()

    def _start_sentence(self, s: str, said: list) -> list:
        """Log the sentence, show it beside the companion, remember it; the list its audio ids go in."""
        log(f"  nova: {s}")
        if getattr(self, "wiring", None):
            self.wiring.reply(s)            # the reply bubble beside the companion, when it is out
        self.recent_said.append(s)
        self._said_at = time.time()
        ids: list = []
        said.append((s, ids))
        return ids

    def _play_pieces(self, s: str, job, said: list, ids: list):
        """Play one sentence as the voice makes it, holding back enough audio that the speaker never runs dry.
        Returns (seconds of audio made, seconds the speaker ran dry, when generation started, learned speed)."""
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
        follows = any(i for _, i in said[:-1])                 # a sentence of this reply was played before
        for made_at, chunk in made_or_skipped(job):
            if self.interrupt.is_set() or self.hush.is_set():      # stop, or the user is talking: queue no more
                break
            t_gen = job.started_at or t_gen        # made ahead of this loop: speed is measured from its start
            chunk = np.asarray(chunk, dtype=np.float32)
            if first:                         # soft start: no click on the first sample
                first = False
                chunk = fade_in(chunk, 384)
            made += len(chunk) / 48000
            now_t = time.perf_counter()
            if held is None and play_end is not None and now_t > play_end:
                gaps += now_t - play_end               # the speaker ran dry before this piece
                chunk = fade_in(chunk)                 # no click where the sound resumes
                # Slower than planned (the Mac is busy): hold again, from the speed measured right now, so
                # the rest of the sentence does not stutter piece by piece.
                now_speed = made / max(made_at - t_gen, 1e-3)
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
                    now_speed = made / max(made_at - t_gen, 1e-3)
                    if now_speed < speed:
                        need = max(need, hold_needed(expect, now_speed))
                if made < need or len(held) < 2:
                    continue
                if follows:
                    self._log_gap()
                play_end = self._queue_sound(held, ids)
                held = None
            else:
                ids.append(self.audio.play(chunk))
                self.first_words_at = getattr(self, "first_words_at", None) or time.perf_counter()
            self.first_audio_at = self.first_audio_at or time.perf_counter()
        if held and not self.interrupt.is_set() and not self.hush.is_set():
            if follows:
                self._log_gap()
            self._queue_sound(held, ids)
            self.first_audio_at = self.first_audio_at or time.perf_counter()
        return made, gaps, t_gen, speed

    def _queue_sound(self, chunks: list, ids: list) -> float:
        """Queue held pieces to play one after another, after whatever still plays. Returns when they end."""
        at = max(time.perf_counter(), getattr(self, "_play_until", 0.0))
        for c in chunks:
            ids.append(self.audio.play(c))
            at += len(c) / 48000
        self.first_words_at = getattr(self, "first_words_at", None) or time.perf_counter()
        self._play_until = at
        return at

    def _note_speed(self, job, t_gen: float, made: float, gaps: float, speed: float) -> None:
        """Learn how fast this voice makes speech, and say when the speaker ran dry."""
        el = (job.done_at or time.perf_counter()) - t_gen
        if made > 0.6 and el > 0:
            self._tts_speed = 0.6 * speed + 0.4 * min(made / el, 50.0)      # a recorded line is instant
            cloud_voice.save_speed(self)
        if gaps > 0.05:
            heard = ears_mod.busy_between(t_gen, t_gen + el)
            log(f"  (voice gaps {gaps * 1000:.0f} ms in that sentence; speed {made / max(el, 1e-6):.2f}x, "
                f"speech recognition ran {heard:.1f}s of it)")

    def _spoken_text(self, said: list, played) -> str:
        """What was said, cut where the person interrupted: whole sentences, then the part that played."""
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
        return " ".join(spoken)

    def _say(self, text):
        while getattr(self, "_ahead", None) and self.talking_ahead():      # their sentence first (app/ahead.py)
            time.sleep(0.03)
        hush = getattr(self, "hush", None)
        if hush is not None and not getattr(getattr(self, "listener", None), "in_speech", False):
            hush.clear()                   # left by an earlier interruption; a model round is not what clears it here
        q: queue.Queue = queue.Queue()
        q.put(text)
        q.put(None)
        self.speak_stream(q, threading.Event())
