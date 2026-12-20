"""Shared types for Live mode: one always-on realtime session (voice plus screen).

Ported from Freefall src/freefall/live/base.py and providers/gemini_live.py. Nova is threaded, so the
backends are synchronous: a reader thread pulls events, other threads push microphone audio and screen
frames. WebSockets use websocket-client (already in Nova's venv).

A live backend is one persistent realtime session with a multimodal model: microphone audio and screen
frames go in continuously, and events come out (user and agent transcripts, agent audio, function calls,
barge-in, usage).
"""
from __future__ import annotations

import base64
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Protocol, Sequence

import numpy as np

# $ per 1M tokens (Freefall research/08-pricing.md, paid tier, 2026-12-14).
# Keys: in_text, in_audio, in_image, out_text, out_audio.
PRICES: dict[str, dict[str, float]] = {
    "gemini-4-live": dict(in_text=0.75, in_audio=3.00, in_image=1.00, out_text=4.50, out_audio=12.00),
    "gpt-realtime-2.1": dict(in_text=4.00, in_audio=32.00, in_image=5.00, out_text=24.00, out_audio=64.00),
    "gpt-realtime-2.1-mini": dict(in_text=0.60, in_audio=10.00, in_image=0.80, out_text=2.40, out_audio=20.00),
}

OUTPUT_RATE = 24_000          # both Gemini Live and OpenAI Realtime speak PCM16 at 24 kHz


class ProviderError(RuntimeError):
    """HTTP, WebSocket or protocol error. Never carries a key (scrub() is applied by the backends)."""


def scrub(text: str, secrets: Sequence[str] = ()) -> str:
    """Remove key values and common token shapes from a message (Freefall redact.py, short form)."""
    t = str(text)
    for s in secrets:
        if s and len(s) >= 8:
            t = t.replace(s, "[redacted]")
    t = re.sub(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]{6,}", r"\1 [redacted]", t, flags=re.I)
    t = re.sub(r"\bsk-[A-Za-z0-9_\-]{8,}", "[redacted]", t)
    t = re.sub(r"\bAIza[0-9A-Za-z_\-]{30,}", "[redacted]", t)
    t = re.sub(r"([?&](?:key|api[_-]?key|access[_-]?token|token)=)[^&\s\"']+", r"\1[redacted]", t, flags=re.I)
    return t


@dataclass
class Usage:
    """Token counts by modality, summed over a session."""

    in_text: int = 0
    in_audio: int = 0
    in_image: int = 0
    out_text: int = 0
    out_audio: int = 0

    def add(self, other: "Usage") -> None:
        for k in self.__dataclass_fields__:
            setattr(self, k, getattr(self, k) + getattr(other, k))

    def cost(self, model: str) -> float:
        p = PRICES.get(model)
        if p is None:
            return 0.0
        return sum(getattr(self, k) * p[k] for k in p) / 1e6

    def total(self) -> int:
        return sum(getattr(self, k) for k in self.__dataclass_fields__)


@dataclass
class LiveEvent:
    """One thing that happened in the live session.

    kind: transcript_in | transcript_out | audio_out | tool_call | tool_cancel |
          interrupted | activity | turn_complete | usage | error | closed
    """

    kind: str
    text: str = ""
    final: bool = False
    call_id: str = ""
    name: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    audio: bytes = b""
    rate: int = OUTPUT_RATE
    active: bool = False
    usage: Usage | None = None


@dataclass
class Frame:
    """One JPEG screen frame (or a crop of one)."""

    jpeg: bytes
    width: int
    height: int
    t: float = 0.0
    seq: int = 0
    meta: dict[str, Any] = field(default_factory=dict)
    mime: str = "image/jpeg"

    def b64(self) -> str:
        return base64.b64encode(self.jpeg).decode("ascii")

    def data_url(self) -> str:
        return f"data:{self.mime};base64,{self.b64()}"


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


class LiveBackend(Protocol):
    name: str
    model: str
    max_fps: float          # frames per second the provider accepts
    audio_rate: int         # PCM16 sample rate the provider wants (we resample if needed)
    prefers_crops: bool     # each image is a separate, costly item: send changed regions

    def connect(self, system: str, tools: Sequence[ToolSpec]) -> None: ...
    def send_audio(self, pcm: bytes, rate: int) -> None: ...
    def send_frame(self, frame: Frame, note: str = "") -> bool: ...
    def send_text(self, text: str) -> None: ...
    def send_tool_result(self, call_id: str, name: str, result: dict) -> None: ...
    def events(self) -> Iterator[LiveEvent]: ...
    def close(self) -> None: ...


# ------------------------------------------------------------------------ audio helpers
def resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    """Linear resample of mono PCM16LE (Freefall resample_pcm16, done with numpy)."""
    if src == dst or not pcm:
        return pcm
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    n = len(a)
    if n == 0:
        return b""
    m = max(1, int(n * dst / src))
    x = np.arange(m, dtype=np.float64) * (src / dst)
    out = np.interp(x, np.arange(n), a)
    return np.clip(out, -32768, 32767).astype("<i2").tobytes()


def float_to_pcm16(samples: np.ndarray) -> bytes:
    s = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (s * 32767.0).astype("<i2").tobytes()


def pcm16_to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def voiced(pcm: bytes, threshold: float = 0.01) -> bool:
    """Cheap energy check on PCM16LE (RMS over full scale), first 100 ms at 24 kHz (Freefall agent.py)."""
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2][:4800], dtype="<i2").astype(np.float64)
    if a.size == 0:
        return False
    a = a[::4]
    return float(np.sqrt(np.mean(a * a))) / 32768 > threshold


# ------------------------------------------------------------------------ WebSocket transport
class WSTransport:
    """websocket-client connection with a send lock. recv() returns text (or bytes) and raises
    ConnectionError when the socket is closed."""

    def __init__(self, url: str, headers: dict[str, str], timeout: float = 15.0):
        import websocket  # websocket-client

        self._mod = websocket
        self._lock = threading.Lock()
        try:
            self.ws = websocket.create_connection(
                url, header=[f"{k}: {v}" for k, v in headers.items()], timeout=timeout,
                enable_multithread=True)
        except Exception as e:     # never echo the URL or headers: they may hold a key
            raise ProviderError(f"could not open the live connection ({type(e).__name__})") from None

    def settimeout(self, t: float | None) -> None:
        self.ws.settimeout(t)

    def send(self, text: str) -> None:
        with self._lock:
            try:
                self.ws.send(text)
            except Exception as e:
                raise ConnectionError(f"send failed ({type(e).__name__})") from None

    def recv(self):
        try:
            opcode, data = self.ws.recv_data()
            if opcode == 8:            # the server closed the socket: keep its reason (no billing, bad model, ...)
                reason = bytes(data[2:]).decode("utf-8", "replace").strip() if data else ""
                raise ConnectionError("closed by the server" + (f": {scrub(reason)[:300]}" if reason else ""))
            return data.decode("utf-8", "replace") if opcode == 1 and isinstance(data, (bytes, bytearray)) else data
        except ConnectionError:
            raise
        except self._mod.WebSocketTimeoutException:
            raise TimeoutError("live receive timed out") from None
        except Exception as e:
            code = getattr(self.ws, "status", None)
            raise ConnectionError(f"closed ({type(e).__name__}{', ' + str(code) if code else ''})") from None

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


Connector = Callable[[str, dict], Any]


def ws_connect(url: str, headers: dict) -> WSTransport:
    return WSTransport(url, headers)
