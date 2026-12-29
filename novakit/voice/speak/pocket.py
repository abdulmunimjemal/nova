"""Nova's voice on this Mac: Pocket TTS by Kyutai (100 million parameters, CC-BY-4.0), the 8-bit MLX weights.

Measured 19 Dec 2026 on this Mac: first sound ready in about 5 ms, 28 times faster than real time, 0.22 GB of
memory at its peak. Nothing but the four files in FILES is needed (141 MB, pinned by revision and SHA-256,
fetched by setup: novakit/voice/listen/downloads.py).

PocketVoice.stream(text, voice) yields 48 kHz float32 pieces, the first after 80 ms of speech. It loads on first
use and again when the files arrive later (setup may still be downloading them), and <p:500> in the text is half
a second of silence.

The model knows only ready-made voices (VOICES). Another one is a line in VOICES and a file in FILES:
kyutai/pocket-tts-without-voice-cloning has more, each with its own licence (huggingface.co/kyutai/tts-voices)."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import numpy as np

from novakit.core import infer, paths
from novakit.core.log import log
from novakit.voice.speak.resample import OUT_RATE, Resampler

DIR = paths.DATA / "models" / "pocket-tts"
MODEL_REPO, MODEL_REV = "mlx-community/pocket-tts-8bit", "ee0d088c10729a33640bac050b8796993f468a53"
VOICE_REPO, VOICE_REV = "kyutai/pocket-tts-without-voice-cloning", "d4fdd22ae8c8e1cb3634e150ebeff1dab2d16df3"
FILES = {   # name: (repo, revision, path there, bytes, sha256)
    "model.safetensors": (MODEL_REPO, MODEL_REV, "model.safetensors", 140230187,
                          "ab014261d3ac916abe7c67406798dfc48a5898d262b93ca5c709c2e4b43e0d37"),
    "tokenizer.model": (VOICE_REPO, VOICE_REV, "tokenizer.model", 59339,
                        "d461765ae179566678c93091c5fa6f2984c31bbe990bf1aa62d92c64d91bc3f6"),
    "alba.safetensors": (VOICE_REPO, VOICE_REV, "embeddings/alba.safetensors", 512088,
                         "ad234695323e4030336b6afc8a050c97e3110603e11ecd8226d9562488300a50"),
    "javert.safetensors": (VOICE_REPO, VOICE_REV, "embeddings/javert.safetensors", 512088,
                           "2e857904ee76657e083b0e92664d21bd133e37df320af6eb04f752e679422d91"),
    "cosette.safetensors": (VOICE_REPO, VOICE_REV, "embeddings/cosette.safetensors", 512088,
                            "ca8926c4f234afa9d722173967e7bebdc6269538ca5910d65f41c3c1317717d3"),
    "fantine.safetensors": (VOICE_REPO, VOICE_REV, "embeddings/fantine.safetensors", 540760,
                            "b6918a2ece002d2d9037ff53c4ea38730175e8798786658b0958443edf49d355"),
}
from novakit.settings.speech import VOICES  # noqa: E402,F401
DEFAULT_VOICE = "alba"

FRAMES_PER_S = 12.5
MAX_TOKENS = 50                    # sentences are joined up to this many tokens, as the model was trained
MAX_PAUSE_MS = 3000
PIECE = 2                          # frames in each piece after the first two (160 ms)
_PAUSE = re.compile(r"<p:(\d+)>")
_ENDS = re.compile(r"(?<=[.!?…])[\"')\]”’]*\s+")
_TITLES = ("mr.", "mrs.", "ms.", "dr.", "prof.", "rev.", "vs.", "e.g.", "i.e.", "st.")


def installed(folder: Path | None = None) -> bool:
    d = Path(folder or DIR)
    return all((d / n).is_file() and (d / n).stat().st_size == f[3] for n, f in FILES.items())


def missing_message() -> str:
    return "Nova's voice (Pocket TTS, 141 MB) is not downloaded yet. Open Nova's setup to download it."


def sentences(text: str) -> list[str]:
    out, start = [], 0
    for m in _ENDS.finditer(text):
        s = text[start:m.end()].strip()
        if s.lower().split()[-1:] and s.lower().split()[-1] in _TITLES:
            continue                           # "Dr. Miller" is one sentence
        out.append(s)
        start = m.end()
    return [s for s in (*out, text[start:].strip()) if s]


def chunks(text: str, count) -> list[str]:
    """The text in pieces of whole sentences, up to MAX_TOKENS each (count: the tokens in a string)."""
    out: list[str] = []
    for s in sentences(text):
        if out and count(out[-1]) + count(s) <= MAX_TOKENS:
            out[-1] += " " + s
        else:
            out.append(s)
    return out


def prepare(text: str) -> tuple[str, int]:
    """The text as the model was trained on it (a capital first, an end mark last, plain apostrophes), and how many
    frames to keep after it says the sentence is over. Kyutai's own code also pads short lines with spaces; here
    that garbled 3 of 39 short replies and no padding none (19 Dec 2026, transcribed back), so it is left out."""
    t = " ".join(text.replace("’", "'").replace("‘", "'").split())
    t = t[0].upper() + t[1:]
    core = t.rstrip("\"'”’)] ")
    if core and core[-1] not in ".!?…":
        t = core.rstrip(",;:-– ") + "."
    return t, (5 if len(t.split()) <= 4 else 3)


def longest_s(line: str) -> float:
    """Seconds of speech this line can take at most. Very short lines sometimes never reach an end mark ("Okay."
    went on for 3 s in 5 of 100 takes); they are stopped here."""
    return 1.2 + max(0.6 * len(re.findall(r"\w+", line)), 0.1 * len(line))


class Onset:
    """Drops the silence before the first word (0.1 to 1.7 s of it, by voice), keeping the 40 ms before it."""
    LEVEL, WINDOW, KEEP = 0.006, 240, 960      # loudness over 10 ms; 960 samples are 40 ms at 24 kHz

    def __init__(self):
        self.held, self.started = np.zeros(0, dtype=np.float32), False

    def feed(self, x: np.ndarray) -> np.ndarray:
        if self.started:
            return x
        x = np.concatenate([self.held, x])
        n = len(x) // self.WINDOW
        loud = np.flatnonzero(np.sqrt(np.mean(x[:n * self.WINDOW].reshape(n, -1) ** 2, axis=1)) > self.LEVEL)
        self.started = len(loud) > 0
        if self.started:
            return x[max(0, loud[0] * self.WINDOW - self.KEEP):]
        self.held = x[-self.KEEP:]
        return x[:0]


class PocketVoice:
    """The voice on this Mac. One sentence is made at a time (a lock), in pieces, from any thread."""
    rate = OUT_RATE

    def __init__(self, folder: Path | str | None = None):
        self.folder = Path(folder or DIR)
        self.net = self.sp = None
        self.primed: dict = {}                 # voice -> the model's state after hearing it
        self.lock = threading.RLock()
        self._said_missing = False
        self.last_used = time.monotonic()      # when it last made sound: the idle release counts from here

    @property
    def ready(self) -> bool:
        return self.net is not None or installed(self.folder)

    def load(self) -> bool:
        """True when the voice can speak. Not downloaded yet: False, and one line in the log."""
        with self.lock:
            if self.net is not None:
                return True
            if not installed(self.folder):
                if not self._said_missing:
                    self._said_missing = True
                    log(f"  ({missing_message()})")
                return False
            import sentencepiece
            from novakit.voice.speak.pocket_net import PocketNet
            self.sp = sentencepiece.SentencePieceProcessor(str(self.folder / "tokenizer.model"))
            held, t0 = infer.footprint(), time.perf_counter()
            self.net = PocketNet.load(self.folder / "model.safetensors")
            self.last_used = time.monotonic()
            log(f"  (voice loaded in {(time.perf_counter() - t0) * 1000:.0f} ms, took {infer.describe(max(0, infer.footprint() - held))})")
            return True

    def release_if_idle(self, idle_s: float, busy=lambda: False, now=time.monotonic) -> bool:
        """Let the model go after idle_s seconds without sound (0: never), unless busy() or it is making sound this
        moment. It loads again by itself on the next line to say. Returns whether it was released."""
        if self.net is None or busy() or not infer.idle_long_enough(self.last_used, now(), idle_s):
            return False
        if not self.lock.acquire(blocking=False):
            return False
        try:
            if self.net is None:
                return False
            idle = now() - self.last_used
            infer.unload("voice", self._drop, say=log, why=f"idle {idle:.0f} s")
            return True
        finally:
            self.lock.release()

    def _drop(self):
        self.net = self.sp = None
        self.primed.clear()

    def _voice(self, name: str | None):
        import mlx.core as mx
        name = name if name in VOICES else DEFAULT_VOICE
        if name not in self.primed:
            self.primed[name] = self.net.prime(mx.load(str(self.folder / f"{name}.safetensors"))["audio_prompt"])
        return self.primed[name]

    def _tokens(self, text: str) -> list[int]:
        return self.sp.encode(text, out_type=int)

    def _frames(self, text: str, voice: str | None):
        """24 kHz frames of up to 80 ms for text without pauses; empty ones are the silence before it."""
        for part in chunks(text, lambda s: len(self._tokens(s))):
            line, tail = prepare(part)
            longest = int((len(line.split()) + 2) * FRAMES_PER_S)
            onset, left = Onset(), int(longest_s(line) * 24000)
            for f in self.net.frames(self._tokens(line), self._voice(voice), longest, tail):
                f = onset.feed(np.asarray(f, dtype=np.float32))
                left -= len(f)
                yield f
                if left <= 0:
                    break

    def stream(self, text: str, voice: str | None = None):
        """48 kHz pieces as they are made: two of 80 ms (a fast first sound), then 160 ms each."""
        if not self.load():
            return
        up = Resampler(24000, OUT_RATE)
        for i, part in enumerate(_PAUSE.split(text)):       # text, milliseconds, text, ...
            if i % 2:
                yield np.zeros(int(OUT_RATE * min(int(part), MAX_PAUSE_MS) / 1000), dtype=np.float32)
                continue
            if not re.search(r"\w", part):
                continue
            made, held = 0, []
            frames = self._frames(part, voice)
            while True:
                with self.lock:                             # held for one frame, not while the piece is played
                    f = next(frames, None)
                    self.last_used = time.monotonic()
                if f is None:
                    break
                if not len(f):
                    continue
                held.append(f)
                made += 1
                if made <= 2 or len(held) == PIECE:
                    yield up.feed(np.concatenate(held))
                    held = []
            if held:
                yield up.feed(np.concatenate(held))

    def generate(self, text: str, voice: str | None = None, output=None) -> np.ndarray:
        """The whole text at once, also written to output (a 48 kHz WAV) when given."""
        got = list(self.stream(text, voice))
        if not got:
            raise RuntimeError(missing_message())
        a = np.concatenate(got)
        if output is not None:
            import soundfile
            soundfile.write(str(output), a, OUT_RATE)
        return a
