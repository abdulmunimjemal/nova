"""Speech to text: the speech recognizer wrapper Nova listens through (Ears)."""
import collections
import threading
import time

import numpy as np
from novakit.core import infer
from novakit.core.log import log
from novakit.voice.listen import engines
from novakit.voice.listen import utterance

MIC_RATE = 16000          # Parakeet expects 16 kHz
_LOCK = threading.RLock()
_RUNS: "collections.deque[tuple[float, float]]" = collections.deque(maxlen=64)   # (start, end) of recent runs


def busy_between(t0: float, t1: float) -> float:
    """Seconds speech recognition ran between t0 and t1 (perf_counter): the voice's stutter log names it."""
    return sum(max(0.0, min(b, t1) - max(a, t0)) for a, b in list(_RUNS))




class Ears:
    """Speech to text through the chosen engine (novakit/voice/listen/engines.py): Fluid Speech Pro by default
    when it is installed (measured: fewer errors than Parakeet v2, far fewer on short commands), else
    Parakeet v2 for English and v3 or Whisper for other languages. Noise tags ("[BLANK_AUDIO]", "(coughing)") are dropped. Failures raise
    speech_engines.SpeechError with a sentence Nova can say."""

    def __init__(self, engine: str = "auto", language: str = "en", base_url: str = "", clean_mode: bool = True):
        self.problem = None
        try:
            self.engine = engines.Engine(engine, language, base_url, clean_mode=clean_mode)
        except (engines.SpeechError, ValueError) as e:      # a chosen engine that cannot run: the default still hears
            self.problem = getattr(e, "message", str(e))
            log(f"(speech engine {engine}: {self.problem} Using the default.)")
            try:
                self.engine = engines.Engine("auto", "en", clean_mode=clean_mode)
            except (engines.SpeechError, ValueError) as e2:  # a new Mac: no speech model downloaded yet
                self.engine = None                           # setup downloads one; configure() picks it up
                self.problem = getattr(e2, "message", str(e2))
                log(f"(no speech model yet: {self.problem})")
                return
        self.transcribe(np.zeros(MIC_RATE, dtype=np.float32))  # warm up

    @property
    def ready(self) -> bool:
        """False until a speech model is downloaded (a fresh install, before setup's download finishes)."""
        return self.engine is not None

    @property
    def name(self) -> str:
        return self.engine.spec if self.engine is not None else "none"

    def configure(self, engine: str, language: str, base_url: str = "", clean_mode: bool = True) -> bool:
        """Apply changed speech settings. True when another engine was loaded; SpeechError if it cannot run
        (the current engine keeps working)."""
        if self.engine is None:
            # still SpeechError while nothing is downloaded
            self.engine = engines.Engine(engine, language, base_url, clean_mode=clean_mode)
            changed = True
        else:
            changed = self.engine.configure(engine, language, base_url, clean_mode)
        if changed:
            self.transcribe(np.zeros(MIC_RATE, dtype=np.float32))
        self.problem = None
        return changed

    def transcribe(self, audio: np.ndarray) -> str:
        if self.engine is None:
            raise engines.SpeechError(self.problem or "My speech model is still downloading.")
        with _LOCK, infer.run(infer.SPEECH):    # the call transcript transcribes on its own thread; one model run at a time, speech first
            t0 = time.perf_counter()
            try:
                return utterance.clean_transcript(self.engine.transcribe(audio))
            finally:
                _RUNS.append((t0, time.perf_counter()))
