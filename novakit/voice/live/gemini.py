"""Gemini Live backend (default model gemini-4-live), synchronous port of Freefall
providers/gemini_live.py (GeminiLiveSession) and live/gemini.py (GeminiLiveBackend).

Audio and video go in through `realtimeInput`, function calls come back as `toolCall` and are answered
with `toolResponse`. The session keeps the 1 fps video cap, context window compression (past the
2-minute audio plus video cap) and session resumption (past the 10-minute socket cap and the 120 s idle
close): a `goAway` or a dropped socket rotates to a new socket with the saved handle.
"""
from __future__ import annotations

import base64
import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping, Sequence
from urllib.parse import urlparse

from .base import (Connector, Frame, LiveEvent, ProviderError, ToolSpec, Usage, resample_pcm16, scrub,
                   ws_connect)

DEFAULT_MODEL = "gemini-4-live"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
AUDIO_RATE = 16_000            # native rate
MEDIA_RESOLUTION = "MEDIA_RESOLUTION_LOW"
MAX_VIDEO_FPS = 1.0
RESUMPTION_HANDLE_TTL_S = 2 * 60 * 60  # 2 hours per Gemini Live API docs
DEFAULT_RECV_TIMEOUT_S = 60.0
# Gemini's JSON schema subset for function parameters (OpenAPI 3 style). Anything else is dropped.
_SCHEMA_KEYS = {"type", "properties", "required", "items", "enum", "description", "nullable", "format",
                "minimum", "maximum", "minItems", "maxItems", "anyOf", "title", "default"}


def build_ws_url(base_url: str = DEFAULT_BASE_URL) -> str:
    """The BidiGenerateContent WebSocket URL from a Gemini REST base URL."""
    parsed = urlparse(base_url or DEFAULT_BASE_URL)
    if parsed.scheme in {"ws", "wss"} and "BidiGenerateContent" in parsed.path:
        return base_url
    scheme = "ws" if parsed.scheme in {"http", "ws"} else "wss"
    host = parsed.netloc or "generativelanguage.googleapis.com"
    segments = [s for s in parsed.path.split("/") if s]
    version = segments[0] if segments and segments[0].startswith("v") else "v1beta"
    return f"{scheme}://{host}/ws/google.ai.generativelanguage.{version}.GenerativeService.BidiGenerateContent"


def gemini_schema(schema: Any) -> Any:
    """Trim a JSON schema to the subset Gemini function declarations accept."""
    if isinstance(schema, list):
        return [gemini_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k not in _SCHEMA_KEYS:
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {name: gemini_schema(sub) for name, sub in v.items()}
        elif k in ("items",):
            out[k] = gemini_schema(v)
        elif k == "anyOf":
            out[k] = [gemini_schema(s) for s in v]
        elif k == "type" and isinstance(v, list):      # ["string", "null"] -> string, nullable
            kinds = [t for t in v if t != "null"]
            out[k] = kinds[0] if kinds else "string"
            if "null" in v:
                out["nullable"] = True
        else:
            out[k] = v
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out


def _decode(raw: str | bytes | bytearray) -> dict[str, Any]:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ProviderError("Gemini Live sent a non-object WebSocket payload")
    return data


def build_setup_message(model: str, *, system_instruction: str = "", tools: Sequence[ToolSpec] = (),
                        silence_ms: int | None = None, voice: str | None = None,
                        resumption_handle: str | None = None) -> dict[str, Any]:
    """The initial `BidiGenerateContentSetup` client message."""
    gen_cfg: dict[str, Any] = {"responseModalities": ["AUDIO"], "mediaResolution": MEDIA_RESOLUTION}
    if voice:
        gen_cfg["speechConfig"] = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}
    setup: dict[str, Any] = {"model": model if model.startswith("models/") else f"models/{model}",
                             "generationConfig": gen_cfg}
    if system_instruction:
        setup["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    if tools:
        setup["tools"] = [{"functionDeclarations": [
            {"name": t.name, "description": t.description,
             **({"parameters": gemini_schema(t.parameters)} if t.parameters else {})} for t in tools]}]
    setup["outputAudioTranscription"] = {}
    setup["inputAudioTranscription"] = {}
    rt_cfg: dict[str, Any] = {"activityHandling": "START_OF_ACTIVITY_INTERRUPTS"}   # barge-in cancels generation
    if silence_ms is not None:
        rt_cfg["automaticActivityDetection"] = {"silenceDurationMs": int(silence_ms)}
    setup["realtimeInputConfig"] = rt_cfg
    setup["contextWindowCompression"] = {"slidingWindow": {}}
    setup["sessionResumption"] = {"handle": resumption_handle} if resumption_handle else {}
    return {"setup": setup}


@dataclass
class LiveSessionState:
    resumption_handle: str | None = None
    resumption_handle_at: float | None = None
    go_away_received: bool = False
    reconnect_count: int = 0
    frames_dropped_rate_limit: int = 0

    def valid_handle(self, now: float) -> str | None:
        if not self.resumption_handle or self.resumption_handle_at is None:
            return None
        if now - self.resumption_handle_at >= RESUMPTION_HANDLE_TTL_S:
            return None
        return self.resumption_handle


class GeminiLiveSession:
    """Persistent Gemini Live WebSocket: 1 fps cap, compression, automatic session resumption."""

    def __init__(self, *, model: str, api_key: str, base_url: str = DEFAULT_BASE_URL,
                 system_instruction: str = "", tools: Sequence[ToolSpec] = (), silence_ms: int | None = None,
                 voice: str | None = None, connector: Connector = ws_connect,
                 clock: Callable[[], float] = time.monotonic):
        self.model = model
        self._key = api_key
        self.base_url = base_url
        self.system_instruction = system_instruction
        self.tools = tuple(tools)
        self.silence_ms = silence_ms
        self.voice = voice
        self.state = LiveSessionState()
        self._connector = connector
        self._clock = clock
        self._ws: Any = None
        self._send_lock = threading.Lock()
        self._last_frame_at: float | None = None
        self._closed = False
        self.last_send_at: float | None = None

    def connect(self) -> None:
        """Open the socket, send `setup`, wait for `setupComplete`."""
        self._closed = False
        url = build_ws_url(self.base_url)
        ws = self._connector(url, {"x-goog-api-key": self._key})
        self._ws = ws
        try:
            self._send_json(build_setup_message(
                self.model, system_instruction=self.system_instruction, tools=self.tools, silence_ms=self.silence_ms,
                voice=self.voice, resumption_handle=self.state.valid_handle(self._clock())))
            self._await_setup_complete(ws)
        except BaseException:
            self.close()
            raise

    def _await_setup_complete(self, ws) -> None:
        deadline = self._clock() + DEFAULT_RECV_TIMEOUT_S
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise ProviderError("Gemini Live setup timed out")
            ws.settimeout(remaining)
            try:
                raw = ws.recv()
            except TimeoutError:
                raise ProviderError("Gemini Live setup timed out") from None
            except ConnectionError as e:
                raise ProviderError(f"Gemini Live WebSocket {scrub(str(e), (self._key,))}") from None
            msg = _decode(raw)
            self._handle_control_fields(msg)
            if "error" in msg:
                err = msg["error"] if isinstance(msg["error"], dict) else {}
                status = err.get("status") or err.get("code") or "unknown"
                raise ProviderError(f"Gemini Live setup error: {scrub(str(status), (self._key,))}")
            if "setupComplete" in msg or "setup_complete" in msg:
                ws.settimeout(None)
                return

    def close(self) -> None:
        self._closed = True
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _send_json(self, payload: dict[str, Any]) -> None:
        if self._ws is None and not self._closed:
            for _ in range(50):           # a socket rotation is in progress: wait for it (5 s)
                time.sleep(0.1)
                if self._ws is not None or self._closed:
                    break
        ws = self._ws
        if ws is None:
            raise ProviderError("Gemini Live WebSocket is not connected")
        with self._send_lock:
            try:
                ws.send(json.dumps(payload))
            except ConnectionError as e:
                raise ProviderError(f"Gemini Live send failed: {scrub(str(e), (self._key,))}") from None
        self.last_send_at = self._clock()

    def recv_message(self) -> dict[str, Any]:
        """Next server message. Rotates after `goAway` and reconnects with the resumption handle when the
        socket drops, so the 10-minute socket cap never ends the session."""
        while True:
            if self.state.go_away_received and self.state.valid_handle(self._clock()):
                if not self._rotate():
                    raise ProviderError("Gemini Live WebSocket rotation failed")
            ws = self._ws
            if ws is None:
                raise ProviderError("Gemini Live WebSocket is not connected")
            try:
                raw = ws.recv()
            except (ConnectionError, TimeoutError) as e:
                if not self._closed and self.state.valid_handle(self._clock()) and self._rotate():
                    continue
                raise ProviderError(f"Gemini Live WebSocket {scrub(str(e), (self._key,))}") from None
            msg = _decode(raw)
            self._handle_control_fields(msg)
            return msg

    def _rotate(self) -> bool:
        """A new socket with the resumption handle."""
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        self.state.reconnect_count += 1
        self.state.go_away_received = False
        try:
            self.connect()
        except Exception:
            return False
        return True

    def send_audio(self, pcm: bytes) -> None:
        if pcm:
            self._send_json({"realtimeInput": {"audio": {
                "mimeType": f"audio/pcm;rate={AUDIO_RATE}", "data": base64.b64encode(pcm).decode("ascii")}}})

    def send_frame(self, frame: Frame) -> bool:
        """JPEG frame with the 1 fps cap. False when dropped by the cap."""
        now = self._clock()
        if self._last_frame_at is not None and now - self._last_frame_at < 1.0 / MAX_VIDEO_FPS:
            self.state.frames_dropped_rate_limit += 1
            return False
        self._last_frame_at = now
        self._send_json({"realtimeInput": {"video": {"mimeType": frame.mime, "data": frame.b64()}}})
        return True

    def send_text(self, text: str) -> None:
        if text:
            self._send_json({"realtimeInput": {"text": text}})

    def _handle_control_fields(self, msg: Mapping[str, Any]) -> None:
        update = msg.get("sessionResumptionUpdate") or msg.get("session_resumption_update")
        if isinstance(update, Mapping):
            handle = update.get("newHandle") or update.get("new_handle")
            if isinstance(handle, str) and handle:
                self.state.resumption_handle = handle
                self.state.resumption_handle_at = self._clock()
        if isinstance(msg.get("goAway") or msg.get("go_away"), Mapping):
            self.state.go_away_received = True


def usage_from(meta: dict[str, Any]) -> Usage:
    """`usageMetadata` -> Usage. Each turn bills the whole context window."""
    u = Usage()
    for d in meta.get("promptTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        m = d.get("modality")
        if m == "AUDIO":
            u.in_audio += n
        elif m in ("IMAGE", "VIDEO"):
            u.in_image += n
        else:
            u.in_text += n
    if not meta.get("promptTokensDetails"):
        u.in_text += int(meta.get("promptTokenCount") or 0)
    for d in meta.get("responseTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        if d.get("modality") == "AUDIO":
            u.out_audio += n
        else:
            u.out_text += n
    if not meta.get("responseTokensDetails"):
        u.out_text += int(meta.get("responseTokenCount") or 0)
    u.out_text += int(meta.get("thoughtsTokenCount") or 0)
    return u


class GeminiLiveBackend:
    max_fps = MAX_VIDEO_FPS
    audio_rate = AUDIO_RATE
    prefers_crops = False          # frames are a video stream: keep them whole

    def __init__(self, model: str = DEFAULT_MODEL, *, api_key: str | None, base_url: str = DEFAULT_BASE_URL,
                 silence_ms: int | None = 300, voice: str | None = None, connector: Connector = ws_connect,
                 clock: Callable[[], float] = time.monotonic):
        if not api_key:
            raise ProviderError("No key for Gemini. Add it with: nova key gemini, or set GEMINI_API_KEY.")
        self.model = (model or DEFAULT_MODEL).removeprefix("models/")
        self.name = f"gemini-live:{self.model}"
        self._key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.silence_ms = silence_ms
        self.voice = voice or None
        self._connector = connector
        self._clock = clock
        self.session: GeminiLiveSession | None = None

    def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        self.session = GeminiLiveSession(model=self.model, api_key=self._key, base_url=self.base_url,
                                         system_instruction=system, tools=tools, silence_ms=self.silence_ms,
                                         voice=self.voice, connector=self._connector, clock=self._clock)
        self.session.connect()

    @property
    def reconnects(self) -> int:
        return self.session.state.reconnect_count if self.session else 0

    @property
    def idle_s(self) -> float:
        s = self.session
        if s is None or s.last_send_at is None:
            return 0.0
        return s._clock() - s.last_send_at

    def send_audio(self, pcm: bytes, rate: int) -> None:
        self.session.send_audio(resample_pcm16(pcm, rate, AUDIO_RATE))

    def send_frame(self, frame: Frame, note: str = "") -> bool:
        return self.session.send_frame(frame)

    def send_text(self, text: str) -> None:
        self.session.send_text(text)

    def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        self.session._send_json({"toolResponse": {"functionResponses": [
            {"id": call_id, "name": name, "response": result}]}})

    def events(self) -> Iterator[LiveEvent]:
        s = self.session
        while True:
            try:
                msg = s.recv_message()
            except ProviderError as exc:
                yield LiveEvent("error", text=str(exc))
                yield LiveEvent("closed")
                return
            if "error" in msg:
                err = msg["error"] if isinstance(msg["error"], dict) else {}
                why = " ".join(str(x) for x in (err.get("status") or err.get("code"), err.get("message")) if x)
                yield LiveEvent("error", text=scrub(why or "error")[:300])
                continue
            call = msg.get("toolCall")
            if isinstance(call, dict):
                for fc in call.get("functionCalls") or []:
                    yield LiveEvent("tool_call", call_id=str(fc.get("id", "")), name=fc.get("name", ""),
                                    args=fc.get("args") or {})
            cancel = msg.get("toolCallCancellation") or msg.get("tool_call_cancellation")
            if isinstance(cancel, dict):
                ids = [str(i) for i in (cancel.get("ids") or [])]
                if ids:
                    yield LiveEvent("tool_cancel", args={"ids": ids})
            va = msg.get("voiceActivity")
            if isinstance(va, dict):
                yield LiveEvent("activity", active=va.get("type") == "ACTIVITY_START")
            sc = msg.get("serverContent")
            if isinstance(sc, dict):
                tx = sc.get("inputTranscription")
                if isinstance(tx, dict) and tx.get("text"):
                    yield LiveEvent("transcript_in", text=tx["text"], final=bool(tx.get("finished")))
                # Text riding on the interrupted message is the tail of the reply just cut off: not shown.
                interrupted = bool(sc.get("interrupted"))
                if interrupted:
                    yield LiveEvent("interrupted")
                turn = sc.get("modelTurn")
                if isinstance(turn, dict):
                    for part in turn.get("parts") or []:
                        if not isinstance(part, dict) or part.get("thought"):
                            continue
                        inline = part.get("inlineData")
                        if isinstance(inline, dict) and inline.get("data"):
                            yield LiveEvent("audio_out", audio=base64.b64decode(inline["data"]), rate=24_000)
                        if part.get("text") and not interrupted:
                            yield LiveEvent("transcript_out", text=part["text"])
                out = sc.get("outputTranscription")
                if isinstance(out, dict) and out.get("text") and not interrupted:
                    yield LiveEvent("transcript_out", text=out["text"])
                if sc.get("turnComplete") and sc.get("interactionStatus") != "IN_PROGRESS":
                    yield LiveEvent("turn_complete")
            meta = msg.get("usageMetadata")
            if isinstance(meta, dict):
                yield LiveEvent("usage", usage=usage_from(meta))

    def close(self) -> None:
        if self.session is not None:
            self.session.close()


def create(model: str, *, api_key: str | None, base_url: str = "", **kw) -> GeminiLiveBackend:
    return GeminiLiveBackend(model or DEFAULT_MODEL, api_key=api_key, base_url=base_url or DEFAULT_BASE_URL, **kw)
