"""Speech-to-text engines for Nova: which model turns the user's voice into text, the language hint, hash-checked
model downloads, and clear errors. Ported from Freefall (audio/stt.py, audio/local_speech.py,
SpeechModel.swift, server/session.py _transcription_error), adapted to Nova: the default engines are the
Parakeet MLX models Nova already runs on the GPU.

Engines (setting speech.engine):
  auto            fluid-pro when it is installed and verified, for English and its other 24 languages;
                  without it parakeet-v2 for English and parakeet-v3 for the others; else a Whisper model
                  if one is installed (measured with bench/stt_eval.py)
  fluid-pro       Fluid Speech Pro (FluidVoice-Labs, CC BY 4.0): Parakeet v3 plus one small block, 8-bit, MLX
                  on this Mac. 25 European languages. speech.clean_mode drops fillers and repeated words.
                  When English is set and it writes another alphabet, the clip is heard again by parakeet-v2.
  parakeet-v2     English only, MLX on this Mac
  parakeet-v3     25 European languages, detects the language itself, MLX on this Mac
  canary-180m     en/de/es/fr, ONNX on this Mac (Freefall's catalog; needs onnx-asr in the venv)
  whisper-small   about 99 languages, ONNX on this Mac (needs onnx-asr)
  whisper-turbo   about 99 languages, ONNX on this Mac (needs onnx-asr)
  whisper-local   a Whisper server on this Mac (loopback only, no key, no redirects, no proxy)
  openai          OpenAI's cloud transcription (opt-in; key file ~/.config/voice-assistant/keys/openai)

Every downloaded file is pinned to one revision and checked against its SHA-256 before it is used, so a
stopped or tampered download never looks installed. After that nothing leaves the Mac to transcribe,
except with the openai engine.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np
from novakit.core import log as core_log
from novakit.settings import registry
from novakit.voice.listen import engines_base
from novakit.voice.listen import engines_models
from novakit.voice.listen import engines_backends
from novakit.voice.listen.engines_backends import failure_message, failure_reason  # noqa: F401  (novakit/app/runtime.py)
from novakit.voice.listen.engines_base import SpeechError  # noqa: F401  (novakit/app/runtime.py, transcribe.py)
from novakit.voice.listen.engines_models import catalog, install  # noqa: F401  (novakit/app/runtime.py)


_lock = threading.Lock()


class Engine:
    """The running engine. Thread-safe: one utterance at a time (the caller already holds a lock)."""

    FALLBACK = "parakeet-v2"      # hears a clip again when fluid-pro wrote another alphabet for English

    def __init__(self, engine="auto", language="en", base_url: str = "", factory=engines_backends.make_backend,
                 clean_mode: bool = True, log: Callable[[str], None] | None = None):
        self.factory = factory
        self.log = log or _log
        self._english = None
        self.configure(engine, language, base_url, clean_mode)

    def configure(self, engine, language, base_url: str = "", clean_mode: bool = True) -> bool:
        """Switch when the settings changed. Returns True when a new backend was loaded. On failure the
        previous backend stays and SpeechError says why."""
        spec, lang = engines_models.resolve(engine, language), engines_base.normalize_language(language)
        key = (spec, base_url, bool(clean_mode) if spec == "fluid-pro" else None)
        if getattr(self, "_key", None) == key:
            self.language = lang
            return False
        with _lock:
            if spec == "fluid-pro":
                backend = self.factory(spec, clean_mode=bool(clean_mode))
            elif spec not in ("whisper-local", "openai") or base_url:
                backend = self.factory(spec, base_url)
            else:
                backend = self.factory(spec)
            self.backend, self._key, self.spec, self.language = backend, key, spec, lang
        return True

    def transcribe(self, audio: np.ndarray) -> str:
        t0 = time.perf_counter()
        audio = np.asarray(audio, dtype=np.float32)
        try:
            text = self.backend.transcribe(audio, self.language)
        except engines_base.SpeechError:
            raise
        except Exception as e:
            raise engines_base.SpeechError(engines_backends.failure_message(self.spec, e), engines_backends.failure_reason(e)) from e
        if self.spec == "fluid-pro" and engines_models.wrong_script(text, self.language):
            text = self._hear_in_english(audio, text)
        self.last_ms = (time.perf_counter() - t0) * 1000
        return text

    def _hear_in_english(self, audio: np.ndarray, text: str) -> str:
        """The script guard: the clip again with the English-only model, loaded the first time it is needed.
        Without it (or if it fails) the first text stays. One log line, never the words."""
        if self._english is None:
            if not engines_models.installed(self.FALLBACK):
                self.log(f"  (speech: another alphabet for English; {self.FALLBACK} is not installed, kept it)")
                return text
            try:
                self._english = self.factory(self.FALLBACK, "")
            except Exception as e:
                self.log(f"  (speech: another alphabet for English; {self.FALLBACK} did not load: "
                         f"{engines_backends.failure_reason(e)})")
                return text
        try:
            again = self._english.transcribe(audio, "en")
        except Exception as e:
            self.log(f"  (speech: another alphabet for English; {self.FALLBACK} failed: {engines_backends.failure_reason(e)})")
            return text
        self.log(f"  (speech: another alphabet for English, heard again with {self.FALLBACK})")
        return again


def _log(line: str) -> None:
    core_log.log(line)


registry.register(
    registry.SettingSpec("speech.language", registry.from_raising(lambda v: engines_base.normalize_language(v) or "auto", ValueError,
                                                                  empty="auto"), owner=__name__),
    registry.SettingSpec("speech.engine", registry.from_raising(engines_models.normalize_engine, ValueError, empty="auto"), owner=__name__),
    registry.SettingSpec("speech.server_url", registry.from_raising(engines_backends.loopback_url, engines_base.SpeechError), owner=__name__))
