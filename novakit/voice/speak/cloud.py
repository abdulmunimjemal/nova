"""Nova's voice in the cloud: each sentence streamed from a text-to-speech API and played as it arrives.

Researched 16 Dec 2026 (the models endpoints of OpenRouter): OpenRouter has a text-to-speech endpoint,
POST /api/v1/audio/speech, with about 50 voices from ElevenLabs, Google Gemini, Microsoft, Deepgram, xAI and
others, one key for all of them. The default is ElevenLabs Turbo v2.5, voice "brian" ($0.04 per 1,000
characters): measured 16 Dec 2026 through OpenRouter, first sound in about 0.68 s (median of warm calls), the
same as Flash v2.5 and in the same band as Grok Voice (0.59 s), Microsoft MAI-Voice Flash (0.64 s) and Kokoro
(0.71 s); Gemini TTS took 2 to 2.4 s. OpenAI's own /v1/audio/speech (gpt-4o-mini-tts) is the second engine, for
when there is an OpenAI key.

A local voice keeps nothing open and needs no key, so the default
voice.engine is local (this Mac); the cloud voice is an option, switched on with one setting.

Engines (setting voice.engine):
  local       the voice on this Mac (Pocket TTS), the default
  auto        the first cloud engine whose key exists (OpenRouter, then OpenAI), else this Mac's voice
  openrouter  OpenRouter /audio/speech (voice.cloud_model, voice.cloud_voice; "" = the defaults below)
  openai      OpenAI /audio/speech

The audio is raw 16-bit PCM (rate from the Content-Type, else voice.cloud_rate, else 24 kHz), turned into
48 kHz float32 pieces for Nova's player, so speak_stream's prebuffer, gap logging and voice.rate (Stretch)
work unchanged. Never silent: no key, an error or no audio within voice.cloud_timeout_s, and the sentence is
spoken by this Mac's voice; after a failure the cloud is retried after voice.cloud_retry_s. A failure with a
key turns the mascot red until the cloud voice works again; no key is quiet (the voice on this Mac is simply
used, exactly as before).

Keys come from providers.keys (Keychain, saved with `nova key openrouter`). A missing key is looked up again
every KEY_RECHECK_S seconds, so a key saved while Nova runs is used within half a minute, no restart.
Keys are never printed or logged; errors carry the HTTP status only.
"""
from __future__ import annotations

import io
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from novakit.brain.providers import keydoctor
from novakit.core import paths
from novakit.brain.providers import keys
from novakit.brain.providers import runtime_errors
from novakit.safety import redact
from novakit.voice.listen import listen_mode
from novakit.voice.speak.resample import OUT_RATE, Resampler

KEY_RECHECK_S = 30.0
FIRST_PIECE_S = 0.04              # the first piece goes out as soon as 40 ms exist (fast first sound)
PIECE_S = 0.12                    # later pieces: about 120 ms each
AUTH_RETRY_S = 600.0              # a refused key (401, 402, 403) is not tried again for ten minutes
ORDER = ("openrouter", "openai")  # voice.engine auto: the first with a key

ENGINES = {
    "openrouter": {"vendor": "openrouter", "url": "https://openrouter.ai/api/v1/audio/speech",
                   "model": "elevenlabs/eleven-turbo-v2.5", "voice": "brian", "name": "OpenRouter"},
    "openai": {"vendor": "openai", "url": "https://api.openai.com/v1/audio/speech",
               "model": "gpt-4o-mini-tts", "voice": "onyx", "name": "OpenAI"},
}
# Rates of models whose reply may not say it (OpenRouter docs: HeyGen pcm is 44.1 kHz mono).
KNOWN_RATES = {"heygen/": 44100}
CLIPS = (("on_it", "On it."), ("ack", "Yes?"), ("here", "I'm here."), ("hello", "Hello, master."),
         ("f_sure", "Sure."), ("f_letme", "Let me see."), ("f_one", "One sec."), *((listen_mode.MODE_CLIPS[m], listen_mode.LINES[m]) for m in listen_mode.MODES))
# The CLIPS said the moment they stop talking, by what the request is (ConversationMixin.filler_purpose picks the group).
# No "Right." or "Okay.": they agree with a statement, and fit neither a thing to do nor a thing to look up.
FILLERS = {"doing": ("f_sure", "on_it"), "thinking": ("f_letme", "f_one")}
CLIP_DIR = Path.home() / "Library/Application Support/Nova/voice/acks"


class CloudVoiceError(RuntimeError):
    """`body` is the company's error text (keys scrubbed, cut short), read only to tell a refused key, no credit and a
    rate limit apart (novakit/brain/providers/runtime_errors.py); it is not part of the message."""

    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass(frozen=True)
class Pick:
    engine: str
    model: str
    voice: str
    url: str

    @property
    def ident(self) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "-", f"cloud-{self.engine}-{self.model}-{self.voice}")[:120]


def config(settings) -> dict:
    try:
        v = (settings.get() or {}).get("voice") or {}
    except Exception:
        v = {}
    return {"engine": str(v.get("engine") or "local"), "model": str(v.get("cloud_model") or ""),
            "voice": str(v.get("cloud_voice") or ""), "timeout_s": float(v.get("cloud_timeout_s") or 3.0),
            "retry_s": float(v.get("cloud_retry_s") if v.get("cloud_retry_s") is not None else 60),
            "rate": int(v.get("cloud_rate") or 0), "replies": v.get("replies", True)}


# ----------------------------------------------------------------------------------------- keys
class Keys:
    """The key of each vendor, looked up again every KEY_RECHECK_S while it is missing (never printed)."""

    def __init__(self, lookup=None, clock=time.monotonic):
        self.lookup = lookup or _lookup
        self.clock = clock
        self.have: dict[str, str] = {}
        self.checked: dict[str, float] = {}
        self.lock = threading.Lock()

    def get(self, vendor: str) -> str:
        with self.lock:
            if self.have.get(vendor):
                return self.have[vendor]
            now = self.clock()
            if vendor in self.checked and now - self.checked[vendor] < KEY_RECHECK_S:
                return ""
            self.checked[vendor] = now
        k = ""
        try:
            k = self.lookup(vendor) or ""
        except Exception:
            k = ""
        with self.lock:
            if k:
                self.have[vendor] = k
        return k

    def refused(self, vendor: str):
        """The key was refused: look it up again next time (the user may have saved a new one)."""
        with self.lock:
            self.have.pop(vendor, None)
            self.checked[vendor] = self.clock()


def _lookup(vendor: str) -> str:
    acct = keys.account(vendor)
    with keys._lock:                       # a key saved by `nova key` in another process: read it fresh
        if not keys._cache.get(acct):
            keys._cache.pop(acct, None)
    return keys.api_key(vendor) or ""


# ----------------------------------------------------------------------------------------- audio
def rate_from(content_type: str, model: str, setting: int) -> int:
    if setting:
        return int(setting)
    m = re.search(r"rate=(\d+)", content_type or "")
    if m:
        return int(m.group(1))
    for prefix, r in KNOWN_RATES.items():
        if model.startswith(prefix):
            return r
    return 24000


def pcm_pieces(byte_chunks, src_rate: int, first_s: float = FIRST_PIECE_S, piece_s: float = PIECE_S):
    """16-bit little-endian PCM bytes, in whatever pieces the network gives, as 48 kHz float32 pieces.
    A WAV header at the start is read (its rate wins) and skipped."""
    rs = None
    carry = b""
    pend: list[np.ndarray] = []
    n_pend = 0
    first = True
    header_checked = False
    rate = src_rate
    for chunk in byte_chunks:
        if not chunk:
            continue
        data = carry + chunk
        if not header_checked:
            if len(data) < 44 and data[:4] == b"RIFF"[: len(data)]:
                carry = data
                continue
            header_checked = True
            if data[:4] == b"RIFF":
                rate, data = _wav_body(data, rate)
        if rs is None:
            rs = Resampler(rate)
        n = len(data) // 2 * 2
        carry = data[n:]
        if not n:
            continue
        x = np.frombuffer(data[:n], dtype="<i2").astype(np.float32) / 32768.0
        pend.append(x)
        n_pend += len(x)
        if n_pend >= rate * (first_s if first else piece_s):
            out = rs.feed(np.concatenate(pend))
            pend, n_pend, first = [], 0, False
            if len(out):
                yield out
    if pend and rs is not None:
        out = rs.feed(np.concatenate(pend))
        if len(out):
            yield out


def _wav_body(data: bytes, rate: int) -> tuple[int, bytes]:
    import struct
    try:
        if data[12:16] == b"fmt ":
            rate = struct.unpack("<I", data[24:28])[0] or rate
        i = data.find(b"data", 12)
        return rate, (data[i + 8:] if i >= 0 else data[44:])
    except Exception:
        return rate, data[44:]


# ----------------------------------------------------------------------------------------- the voice
class CloudVoice:
    """Which cloud voice speaks now, the HTTP stream, and the retry clock after a failure."""

    def __init__(self, keys: Keys | None = None, post=None, clock=time.monotonic):
        self.keys = keys or Keys()
        self.post = post or _post
        self.clock = clock
        self.down_until = 0.0
        self.lock = threading.Lock()

    def pick(self, cfg: dict) -> Pick | None:
        """The cloud voice for these settings, or None (this Mac's voice): engine local, no key, or
        resting after a failure."""
        eng = cfg.get("engine") or "local"
        if eng == "local" or self.clock() < self.down_until:
            return None
        for e in (ORDER if eng == "auto" else (eng,)):
            spec = ENGINES.get(e)
            if spec and self.keys.get(spec["vendor"]):
                return Pick(e, cfg.get("model") or spec["model"], cfg.get("voice") or spec["voice"], spec["url"])
        return None

    def stream(self, pick: Pick, text: str, cfg: dict):
        """48 kHz float32 pieces of `text` in the cloud voice. Raises CloudVoiceError on failure."""
        key = self.keys.get(ENGINES[pick.engine]["vendor"])
        if not key:
            raise CloudVoiceError("no key")
        body = {"model": pick.model, "input": text, "voice": pick.voice, "response_format": "pcm"}
        ctype, chunks = self.post(pick.url, key, body, cfg.get("timeout_s", 3.0))
        if "mpeg" in ctype or "json" in ctype:
            raise CloudVoiceError(f"the voice service sent {ctype.split(';')[0]}, not raw audio")
        yield from pcm_pieces(chunks, rate_from(ctype, pick.model, cfg.get("rate", 0)))

    def failed(self, pick: Pick, e: Exception, cfg: dict) -> str:
        status = getattr(e, "status", None)
        lasting = status in (401, 402, 403)
        try:
            d = runtime_errors.diagnose(ENGINES[pick.engine]["vendor"], e)
            lasting = lasting or (d is not None and d.code in runtime_errors.HOLD_CODES)   # 429 insufficient_quota
        except Exception:
            pass
        wait = AUTH_RETRY_S if lasting else float(cfg.get("retry_s", 60))
        if status in (401, 403):
            self.keys.refused(ENGINES[pick.engine]["vendor"])
        with self.lock:
            self.down_until = self.clock() + wait
        why = f"HTTP {status}" if status else (str(e) if isinstance(e, CloudVoiceError) else type(e).__name__)
        return why


def _post(url: str, key: str, body: dict, timeout_s: float):
    """POST and return (content type, iterator of byte chunks). Errors carry the status only."""
    import requests
    s = _session()
    try:
        r = s.post(url, json=body, stream=True, timeout=(3.0, float(timeout_s)),
                   headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                            "User-Agent": "nova/1"})
    except requests.RequestException as e:
        raise CloudVoiceError("timed out" if isinstance(e, requests.Timeout) else "no connection") from None
    if r.status_code >= 400:
        try:
            body = keydoctor.scrub(r.text[:2000], key)[:600]
        except Exception:
            body = ""
        r.close()
        raise CloudVoiceError(f"HTTP {r.status_code}", r.status_code, body)

    def chunks():
        try:
            yield from r.iter_content(chunk_size=4096)
        except requests.RequestException as e:
            raise CloudVoiceError("timed out" if isinstance(e, requests.Timeout) else "the audio stream broke") from None
        finally:
            r.close()
    return r.headers.get("Content-Type", ""), chunks()


_local = threading.local()


def _session():
    """One connection per thread, kept open: the next sentence skips the TLS handshake."""
    s = getattr(_local, "s", None)
    if s is None:
        import requests
        s = _local.s = requests.Session()
    return s


VOICE = CloudVoice()


# ----------------------------------------------------------------------------------------- Nova wiring
def _settings(nova):
    try:
        return nova._settings()
    except Exception:
        return getattr(getattr(nova, "brain", None), "settings", None)


def speak(nova, text: str, voice: CloudVoice | None = None):
    """Pieces of `text` in the cloud voice, or None when this Mac's voice should say it. The generator yields
    nothing when the cloud failed before the first sound (the caller then uses this Mac's voice)."""
    voice = voice or VOICE
    cfg = config(_settings(nova))
    pick = voice.pick(cfg)
    if pick is None:
        return None
    if getattr(nova, "_clips_for", None) != pick.ident and not getattr(nova, "_clips_busy", False):
        nova._clips_busy = True                  # the short replies ("On it.", "Sure.") in the same voice
        threading.Thread(target=_remake_clips, args=(nova,), daemon=True).start()
    return _run(nova, voice, pick, text, cfg)


def _run(nova, voice: CloudVoice, pick: Pick, text: str, cfg: dict):
    got = False
    try:
        for piece in voice.stream(pick, text, cfg):
            got = True
            yield piece
    except Exception as e:
        why = voice.failed(pick, e, cfg)
        _log(nova, f"  (cloud voice failed: {why}; {'rest of the sentence lost' if got else 'this Mac speaks'})")
        try:
            said = runtime_errors.report(nova, "voice", ENGINES[pick.engine]["vendor"], e,
                                         suffix=". Until then I'm using the voice on this Mac",
                                         codes=runtime_errors.LASTING_CODES)
        except Exception:
            said = None
        if said is None:
            _problem(nova, f"My cloud voice is not working ({why}), so I am using the voice on this Mac")
        return
    if got:
        _problem(nova, None)
        try:
            runtime_errors.TRACKER.succeeded(ENGINES[pick.engine]["vendor"], "voice")   # the connection is back
        except Exception:
            pass


def _problem(nova, msg):
    try:
        nova.problem("voice", msg)
    except Exception:
        pass


def _log(nova, msg):
    """Nova's log line (the same as novakit.core.log.log; kept here so a log failure never stops the voice)."""
    try:
        print(redact.log_line(msg), flush=True)
    except Exception:
        pass


def engine_key(nova, voice: CloudVoice | None = None) -> str:
    """Which voice will speak the next sentence: "local" or the cloud voice's id (its learned speed)."""
    pick = (voice or VOICE).pick(config(_settings(nova)))
    return pick.ident if pick else "local"


LOCAL_SPEED = 8.0       # this Mac's voice before it has been measured here
CLOUD_SPEED = 1.2       # faster than real time: speak_stream holds only its 0.15 s cushion (hold_needed)


def load_speed(nova, voice: CloudVoice | None = None):
    """The speed speak_stream plans its prebuffer with. This Mac's voice keeps its learned speed
    (28x real time on a quiet Mac). A cloud voice arrives in a burst after the first byte (a whole sentence
    within 0.1 to 0.9 s of the first piece, 5 to 40 times real time), so it is planned at CLOUD_SPEED, faster
    than real time: only the 0.15 s cushion is held (with 0.15 s held the measured gaps were 0 ms)."""
    key = engine_key(nova, voice)
    speeds = nova.__dict__.setdefault("_tts_speeds", {})
    prev = getattr(nova, "_tts_speed_key", None)
    if prev == "local" and hasattr(nova, "_tts_speed"):
        speeds[prev] = nova._tts_speed
    if key != "local":
        nova._tts_speed = CLOUD_SPEED
    elif prev != key:
        nova._tts_speed = speeds.get(key) or _saved_speed() or LOCAL_SPEED
    nova._tts_speed_key = key


SPEED_FILE = "voice_speed.json"


def _saved_speed() -> float | None:
    """This Mac's voice speed as last measured (kept across restarts, so the first sentences after a start
    are planned from a real number, not a guess)."""
    try:
        v = float(json.loads((paths.DATA / SPEED_FILE).read_text()).get("local"))
        return v if 0.05 < v < 500 else None
    except Exception:
        return None


def save_speed(nova) -> None:
    if getattr(nova, "_tts_speed_key", "local") != "local":
        return
    try:
        (paths.DATA / SPEED_FILE).write_text(json.dumps({"local": round(float(nova._tts_speed), 3)}))
    except Exception:
        pass


def collect(voice: CloudVoice, pick: Pick, text: str, cfg: dict) -> np.ndarray:
    return np.concatenate(list(voice.stream(pick, text, cfg)) or [np.zeros(0, dtype=np.float32)])


def clips_for(pick: Pick, voice: CloudVoice, cfg: dict, folder: Path | None = None) -> dict:
    """The short replies in this cloud voice, made once and kept on disk (48 kHz WAV)."""
    import soundfile as sf
    d = (folder or CLIP_DIR) / pick.ident
    d.mkdir(parents=True, exist_ok=True)
    out = {}
    for key, text in CLIPS:
        f = d / f"{key}.wav"
        try:
            if not f.exists():
                a = collect(voice, pick, text, cfg)
                if not 0.15 < len(a) / OUT_RATE < 3.0:
                    continue
                buf = io.BytesIO()
                sf.write(buf, a, OUT_RATE, format="WAV", subtype="PCM_16")
                tmp = f.with_suffix(".part")
                tmp.write_bytes(buf.getvalue())
                tmp.replace(f)
            a, sr = sf.read(str(f), dtype="float32")
            if sr != OUT_RATE or not len(a):
                continue
            out[key] = fade_edges(a)
        except Exception:
            continue
    return out


def use_clips(nova, voice: CloudVoice | None = None) -> bool:
    """Put the cloud voice's short replies in place of this Mac's, when the cloud voice speaks."""
    voice = voice or VOICE
    cfg = config(_settings(nova))
    pick = voice.pick(cfg)
    if pick is None:
        return False
    got = clips_for(pick, voice, cfg)
    if not got:
        return False
    put_clips(nova, got)
    nova._clips_for = pick.ident
    return True


def fade_edges(a: np.ndarray) -> np.ndarray:
    """A 10 ms fade at both ends of a saved short line."""
    n = min(len(a), 480)
    a[:n] *= np.linspace(0, 1, n, dtype=np.float32)
    a[-n:] *= np.linspace(1, 0, n, dtype=np.float32)
    return a


def put_clips(nova, got: dict) -> None:
    """Give Nova the short lines it has audio for (CLIPS keys); what is missing keeps what it had."""
    for k in ("on_it", "ack", "here", "hello"):
        if k in got:
            setattr(nova, k, got[k])
    if "f_letme" in got:
        nova.let_me = got["f_letme"]          # played when the model starts a web search
    fill = {p: [(k, got[k]) for k in keys if k in got] for p, keys in FILLERS.items()}
    nova.fillers = {**(getattr(nova, "fillers", None) or {}), **{p: clips for p, clips in fill.items() if clips}}
    modes = {m: got[k] for m, k in listen_mode.MODE_CLIPS.items() if k in got}
    if modes:
        nova.mode_clips = {**(getattr(nova, "mode_clips", None) or {}), **modes}


def _remake_clips(nova):
    try:
        if not use_clips(nova):
            nova._clips_for = None
    except Exception:
        pass
    finally:
        nova._clips_busy = False
