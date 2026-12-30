"""The ways to turn speech into text: MLX Parakeet, FluidAudio, ONNX and an HTTP service, and the sentence for a failure."""
from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import wave
import numpy as np
from novakit.voice.listen import engines_base
from novakit.voice.listen import engines_models
from novakit.voice.listen import tdt_cpu


# ----------------------------------------------------------------------------- backends
class MLXParakeet:
    def __init__(self, spec: str):
        import mlx.core as mx
        from parakeet_mlx import from_pretrained
        from parakeet_mlx.audio import get_logmel
        path = engines_models.model_path(spec)
        if path is None:
            raise engines_base.SpeechError(engines_models.problem(spec) or f"The speech model {spec} is missing.")
        self.mx, self.get_logmel = mx, get_logmel
        self.model = from_pretrained(str(path))
        self.name = spec

    def transcribe(self, audio: np.ndarray, language: str = "") -> str:
        mel = self.get_logmel(self.mx.array(audio, dtype=self.mx.float32), self.model.preprocessor_config)
        return self.model.generate(mel)[0].text.strip()


def settle(model):
    """Finish every array an MLX model still holds as unfinished work, private buffers included. Such work can only
    be done on the thread that loaded the model, so without this, speech to text failed on every other thread
    (the early transcript and its stop words, silently). Returns the model."""
    import mlx.core as mx
    for _, m in model.named_modules():
        mx.eval([v for v in (*vars(m).values(), *dict(m).values()) if isinstance(v, mx.array)])
    return model


class FluidPro:
    """Fluid Speech Pro, 8-bit, through the loader that ships with the model (fluid_speech_mlx.py, under the
    model's licence). The loader is imported by file path from Nova's verified model folder, never from
    sys.path, and its bytes are checked against the pinned hash before they run. The encoder runs on the GPU,
    the decoding loop on the CPU (tdt_cpu.py)."""

    LOADER = "fluid_speech_mlx.py"
    BITS = 8

    def __init__(self, spec: str = "fluid-pro", clean_mode: bool = True):
        folder = engines_models.model_dir(spec)
        if not engines_models.verified(spec) or engines_models.model_path(spec) != folder:
            raise engines_base.SpeechError(engines_models.problem(spec) or f"The speech model {spec} does not match its pinned files. "
                                                "Download it again.")
        self.fsm = load_loader(spec)
        self.model = tdt_cpu.decode_on_cpu(settle(self.fsm.load(str(folder), bits=self.BITS, clean_mode=bool(clean_mode))))
        self.name, self.clean_mode = spec, bool(clean_mode)

    def transcribe(self, audio: np.ndarray, language: str = "") -> str:
        mel = self.fsm.log_mel(np.asarray(audio, dtype=np.float32), self.model.preprocessor_config)
        return self.model.generate(mel)[0].text.strip()


def load_loader(spec: str = "fluid-pro"):
    """The model's own loader module, from its file in Nova's model folder and only if its hash matches."""
    import importlib.util
    folder = engines_models.model_dir(spec)
    name = FluidPro.LOADER
    path = folder / name
    _, size, sha = engines_models.MODELS[spec].files[name]
    try:
        src = path.read_bytes()
    except OSError as e:
        raise engines_base.SpeechError(f"The speech model {spec} is missing its loader. Download it again.") from e
    if len(src) != size or hashlib.sha256(src).hexdigest() != sha:
        raise engines_base.SpeechError(f"The loader of {spec} is not the expected one. Download it again.")
    mod_spec = importlib.util.spec_from_file_location(f"nova_{spec.replace('-', '_')}_loader", path)
    if mod_spec is None:
        raise engines_base.SpeechError(f"The loader of {spec} cannot be read.")
    module = importlib.util.module_from_spec(mod_spec)
    exec(compile(src, str(path), "exec"), module.__dict__)     # the checked bytes, never a cached copy
    return module


class ONNXModel:
    """Freefall's local_speech.Model: onnx-asr on the CPU."""

    THREADS = 4

    def __init__(self, spec: str):
        if (why := engines_models.problem(spec)) is not None:
            raise engines_base.SpeechError(why)
        import onnx_asr
        import onnxruntime as ort
        m = engines_models.MODELS[spec]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = min(self.THREADS, os.cpu_count() or 1)
        opts.log_severity_level = 3
        self.spec, self.languages = spec, m.languages
        self.asr = onnx_asr.load_model(m.kind, str(engines_models.model_dir(spec)), quantization=m.variant, sess_options=opts,
                                       providers=["CPUExecutionProvider"])
        self.name = spec

    def transcribe(self, audio: np.ndarray, language: str = "") -> str:
        if len(audio) < engines_base.RATE // 10:
            return ""
        opts = {}
        if self.languages:
            opts["language"] = language if language in self.languages else self.languages[0]
        return str(self.asr.recognize(np.asarray(audio, dtype=np.float32), sample_rate=engines_base.RATE, **opts)).strip()


def wav_bytes(audio: np.ndarray, rate: int = engines_base.RATE) -> bytes:
    pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _multipart(fields: dict, wav: bytes) -> tuple[bytes, str]:
    boundary = "nova" + hashlib.sha1(os.urandom(8)).hexdigest()
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.wav\"\r\n"
              f"Content-Type: audio/wav\r\n\r\n".encode() + wav + b"\r\n")
    out.write(f"--{boundary}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={boundary}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def loopback_url(url: str) -> str:
    """The base URL if it is on this Mac's loopback interface (literal 127.0.0.0/8 or ::1), else raise.
    'localhost' is refused: /etc/hosts could point it elsewhere."""
    try:
        u = urllib.parse.urlsplit(str(url).strip())
    except ValueError as e:
        raise engines_base.SpeechError(f"The local speech server address {url!r} is not a URL.") from e
    if u.scheme not in ("http", "https") or not u.hostname:
        raise engines_base.SpeechError(f"The local speech server address must look like {engines_base.LOCAL_URL}.")
    try:
        ok = ipaddress.ip_address(u.hostname).is_loopback
    except ValueError:
        ok = False
    if not ok:
        raise engines_base.SpeechError("The local speech server must listen on 127.0.0.1 (this Mac only).")
    if u.username or u.password:
        raise engines_base.SpeechError("The local speech server address must not carry a user name or password.")
    return str(url).strip().rstrip("/")


class HTTPTranscription:
    """OpenAI-compatible /audio/transcriptions: the loopback Whisper server (no key, no proxy, no redirects)
    or OpenAI's cloud (opt-in, with the user's key)."""

    def __init__(self, spec: str, base_url: str = "", model: str = "", timeout_s: float = 30.0):
        self.name = spec
        self.local = spec == "whisper-local"
        if self.local:
            self.base_url = loopback_url(base_url or engines_base.LOCAL_URL)
            self.model = model or "whisper-1"
            self.key = ""
        else:
            self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
            self.model = model or "gpt-4o-mini-transcribe"
            self.key = engines_base.openai_key()
        self.timeout_s = timeout_s
        handlers = [_NoRedirect()]
        if self.local:
            handlers.append(urllib.request.ProxyHandler({}))     # a proxy would carry the audio off the Mac
        self.opener = urllib.request.build_opener(*handlers)
        self.last_fields: dict = {}

    def transcribe(self, audio: np.ndarray, language: str = "") -> str:
        if not self.local and not self.key:
            raise engines_base.SpeechError("The OpenAI speech engine has no key. Put it in ~/.config/voice-assistant/keys/openai, "
                              "or switch back to the speech model on this Mac.", "no API key")
        fields = {"model": self.model, "response_format": "json"}
        if language:
            fields["language"] = language
        self.last_fields = dict(fields)
        body, ctype = _multipart(fields, wav_bytes(audio))
        headers = {"Content-Type": ctype, "User-Agent": "curl/8.4.0"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        req = urllib.request.Request(f"{self.base_url}/audio/transcriptions", data=body, headers=headers)
        try:
            with self.opener.open(req, timeout=self.timeout_s) as r:
                return (json.loads(r.read().decode("utf-8", "replace")).get("text") or "").strip()
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                raise engines_base.SpeechError("The speech server answered with a redirect; refused.", f"HTTP {e.code}") from None
            raise engines_base.SpeechError(f"Transcription failed (HTTP {e.code}).", f"HTTP {e.code}") from None
        except (TimeoutError, OSError) as e:
            reason = failure_reason(e)
            if self.local:
                raise engines_base.SpeechError(f"No speech server answers at {self.base_url}. Start it, or switch back to the "
                                  "speech model on this Mac.", reason) from None
            raise engines_base.SpeechError({"timed out": "The speech service timed out. Try again.",
                               "no server answered": "I cannot reach the speech service.",
                               }.get(reason, "The speech service connection failed."), reason) from None


def failure_reason(exc: BaseException) -> str:
    """A short reason for a failed transcription: a status code or the kind of failure, never the
    provider's response text (Freefall's stt_failure_reason)."""
    if isinstance(exc, engines_base.SpeechError):
        return exc.reason
    if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
        return "timed out"
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, (ConnectionRefusedError, urllib.error.URLError)):
        return "no server answered"
    if isinstance(exc, OSError):
        return "network error"
    if m := re.search(r"\bHTTP (\d{3})\b", str(exc)):
        return f"HTTP {m.group(1)}"
    if isinstance(exc, (RuntimeError, ValueError, MemoryError)) and str(exc).strip():
        # A local engine's own error (MLX, Metal, the model files): no provider text can be in it, and without
        # it a failure cannot be told apart ("RuntimeError" alone while the voice was speaking).
        return f"{type(exc).__name__}: {' '.join(str(exc).split())[:120]}"
    return type(exc).__name__


def failure_message(engine: str, exc: BaseException) -> str:
    """The sentence Nova says when speech could not be turned into text (Freefall's _transcription_error,
    worded for a voice assistant: there is no box to type in)."""
    if isinstance(exc, engines_base.SpeechError):
        return exc.message
    if engine in engines_models.MODELS:
        if isinstance(exc, MemoryError):
            return "My speech recognition ran out of memory. Close something heavy and try again."
        return "I heard you, but my speech recognition on this Mac failed. Please say it again."
    reason = failure_reason(exc)
    if reason.startswith("HTTP "):
        return f"Transcription failed ({reason})."
    return {"timed out": "The speech service timed out. Try again.",
            "no server answered": "I cannot reach the speech service.",
            "network error": "The speech service connection failed."}.get(reason, "Transcription failed. Try again.")


def make_backend(spec: str, base_url: str = "", clean_mode: bool = True):
    if spec in engines_models.MODELS:
        if (why := engines_models.problem(spec)) is not None:
            raise engines_base.SpeechError(why)
        runtime = engines_models.MODELS[spec].runtime
        if runtime == "fluid":
            return FluidPro(spec, clean_mode)
        return MLXParakeet(spec) if runtime == "mlx" else ONNXModel(spec)
    if spec in ("whisper-local", "openai"):
        return HTTPTranscription(spec, base_url)
    raise engines_base.SpeechError(f"I do not know the speech engine {spec!r}.")
