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
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping, Sequence
from urllib.parse import urlparse

from .base import (Connector, Frame, LiveEvent, ProviderError, ToolSpec, Usage, resample_pcm16, scrub,
                   ws_connect)

DEFAULT_MODEL = "gemini-4-live"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_AUDIO_SAMPLE_RATE = 16_000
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


@dataclass
class LiveSessionConfig:
    response_modalities: tuple[str, ...] = ("AUDIO",)
    output_audio_transcription: bool = True
    input_audio_transcription: bool = False
    audio_sample_rate: int = DEFAULT_AUDIO_SAMPLE_RATE
    max_fps: float = MAX_VIDEO_FPS
    enable_context_compression: bool = True
    compression_trigger_tokens: int | None = None
    compression_target_tokens: int | None = None
    enable_session_resumption: bool = True
    activity_handling: str = "START_OF_ACTIVITY_INTERRUPTS"   # barge-in cancels generation
    disable_automatic_vad: bool = False
    silence_duration_ms: int | None = None
    prefix_padding_ms: int | None = None
    turn_coverage: str | None = None
    media_resolution: str | None = None
    thinking_level: str | None = None
    proactive_video: bool = False
    voice: str | None = None            # prebuilt voice name; None = the model's default
    max_reconnects: int = 3
    recv_timeout_s: float = DEFAULT_RECV_TIMEOUT_S

    def clamped_min_frame_interval(self) -> float:
        fps = min(max(self.max_fps, 0.05), MAX_VIDEO_FPS)
        return 1.0 / fps


def build_setup_message(model: str, cfg: LiveSessionConfig, *, system_instruction: str = "",
                        tools: Sequence[ToolSpec] = (), max_tokens: int | None = None,
                        resumption_handle: str | None = None) -> dict[str, Any]:
    """The initial `BidiGenerateContentSetup` client message."""
    model_resource = model if model.startswith("models/") else f"models/{model}"
    gen_cfg: dict[str, Any] = {"responseModalities": list(cfg.response_modalities)}
    if max_tokens is not None and max_tokens > 0:
        gen_cfg["maxOutputTokens"] = max_tokens
    if cfg.media_resolution:
        gen_cfg["mediaResolution"] = cfg.media_resolution
    if cfg.thinking_level:
        gen_cfg["thinkingConfig"] = {"thinkingLevel": cfg.thinking_level}
    if cfg.voice:
        gen_cfg["speechConfig"] = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": cfg.voice}}}
    setup: dict[str, Any] = {"model": model_resource, "generationConfig": gen_cfg}
    if system_instruction:
        setup["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    if tools:
        # Deeper thinking on gemini-4-live (LOW/MEDIUM/HIGH) requires NON_BLOCKING declarations.
        non_blocking = bool(cfg.thinking_level and cfg.thinking_level.strip().upper() in {"LOW", "MEDIUM", "HIGH"})
        setup["tools"] = [{"functionDeclarations": [
            {"name": t.name, "description": t.description,
             **({"parameters": gemini_schema(t.parameters)} if t.parameters else {}),
             **({"behavior": "NON_BLOCKING"} if non_blocking else {})}
            for t in tools]}]
    if cfg.output_audio_transcription:
        setup["outputAudioTranscription"] = {}
    if cfg.input_audio_transcription:
        setup["inputAudioTranscription"] = {}
    rt_cfg: dict[str, Any] = {"activityHandling": cfg.activity_handling}
    aad: dict[str, Any] = {}
    if cfg.disable_automatic_vad:
        aad["disabled"] = True
    if cfg.silence_duration_ms is not None:
        aad["silenceDurationMs"] = int(cfg.silence_duration_ms)
    if cfg.prefix_padding_ms is not None:
        aad["prefixPaddingMs"] = int(cfg.prefix_padding_ms)
    if aad:
        rt_cfg["automaticActivityDetection"] = aad
    if cfg.turn_coverage:
        rt_cfg["turnCoverage"] = cfg.turn_coverage
    setup["realtimeInputConfig"] = rt_cfg
    if cfg.enable_context_compression:
        sliding: dict[str, Any] = {}
        if cfg.compression_target_tokens is not None:
            sliding["targetTokens"] = str(int(cfg.compression_target_tokens))
        comp: dict[str, Any] = {"slidingWindow": sliding}
        if cfg.compression_trigger_tokens is not None:
            comp["triggerTokens"] = str(int(cfg.compression_trigger_tokens))
        setup["contextWindowCompression"] = comp
    if cfg.enable_session_resumption:
        resumption: dict[str, Any] = {}
        if resumption_handle:
            resumption["handle"] = resumption_handle
        setup["sessionResumption"] = resumption
    if cfg.proactive_video:
        setup["proactivity"] = {"proactiveAudio": True, "proactiveVideo": True}
    return {"setup": setup}


@dataclass
class LiveSessionState:
    resumption_handle: str | None = None
    resumption_handle_at: float | None = None
    resumable: bool = False
    go_away_received: bool = False
    go_away_time_left: str | None = None
    reconnect_count: int = 0
    interrupted_count: int = 0
    frames_sent: int = 0
    frames_dropped_rate_limit: int = 0
    audio_bytes_sent: int = 0
    cancelled_tool_ids: list[str] = field(default_factory=list)

    def valid_handle(self, now: float | None = None) -> str | None:
        if not self.resumption_handle or self.resumption_handle_at is None:
            return None
        ts = time.monotonic() if now is None else now
        if (ts - self.resumption_handle_at) >= RESUMPTION_HANDLE_TTL_S:
            return None
        return self.resumption_handle


class GeminiLiveSession:
    """Persistent Gemini Live WebSocket: 1 fps cap, compression, automatic session resumption."""

    def __init__(self, *, model: str, api_key: str, base_url: str = DEFAULT_BASE_URL,
                 config: LiveSessionConfig | None = None, system_instruction: str = "",
                 tools: Sequence[ToolSpec] = (), max_tokens: int | None = None,
                 connector: Connector = ws_connect, clock: Callable[[], float] = time.monotonic):
        self.model = model.removeprefix("models/")
        self._key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.config = config or LiveSessionConfig()
        self.system_instruction = system_instruction
        self.tools = tuple(tools)
        self.max_tokens = max_tokens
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
                self.model, self.config, system_instruction=self.system_instruction, tools=self.tools,
                max_tokens=self.max_tokens, resumption_handle=self.state.valid_handle(self._clock())))
            self._await_setup_complete(ws)
        except BaseException:
            self.close()
            raise

    def _await_setup_complete(self, ws) -> None:
        deadline = self._clock() + self.config.recv_timeout_s
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise ProviderError("Gemini Live setup timed out")
            if hasattr(ws, "settimeout"):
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
                if hasattr(ws, "settimeout"):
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

    def send_tool_response(self, responses: Sequence[Mapping[str, Any]]) -> None:
        self._send_json({"toolResponse": {"functionResponses": [dict(r) for r in responses]}})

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
                if not self._closed and self.state.valid_handle(self._clock()) \
                        and self.state.reconnect_count < self.config.max_reconnects and self._rotate():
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

    def send_audio(self, pcm_chunk: bytes, *, sample_rate: int | None = None) -> None:
        if not pcm_chunk:
            return
        rate = sample_rate or self.config.audio_sample_rate
        self.state.audio_bytes_sent += len(pcm_chunk)
        self._send_json({"realtimeInput": {"audio": {
            "mimeType": f"audio/pcm;rate={rate}", "data": base64.b64encode(pcm_chunk).decode("ascii")}}})

    def send_audio_end(self) -> None:
        self._send_json({"realtimeInput": {"audioStreamEnd": True}})

    def send_frame(self, frame: Frame, *, wait: bool = False) -> bool:
        """JPEG frame with the 1 fps cap. False when dropped by the cap (wait=False)."""
        min_interval = self.config.clamped_min_frame_interval()
        now = self._clock()
        if self._last_frame_at is not None:
            elapsed = now - self._last_frame_at
            if elapsed < min_interval:
                if not wait:
                    self.state.frames_dropped_rate_limit += 1
                    return False
                time.sleep(min_interval - elapsed)
                now = self._clock()
        self._last_frame_at = now
        self.state.frames_sent += 1
        self._send_json({"realtimeInput": {"video": {"mimeType": frame.mime, "data": frame.b64()}}})
        return True

    def send_text(self, text: str) -> None:
        if text:
            self._send_json({"realtimeInput": {"text": text}})

    def cancel(self) -> None:
        """Barge-in: a clientContent message interrupts in-flight generation."""
        if self._ws is not None and not self._closed:
            try:
                if self.config.disable_automatic_vad:
                    self._send_json({"realtimeInput": {"activityStart": {}}})
                else:
                    self._send_json({"clientContent": {"turns": [], "turnComplete": False}})
            except Exception:
                pass

    def _handle_control_fields(self, msg: Mapping[str, Any]) -> None:
        update = msg.get("sessionResumptionUpdate") or msg.get("session_resumption_update")
        if isinstance(update, Mapping):
            self.state.resumable = bool(update.get("resumable", False))
            handle = update.get("newHandle") or update.get("new_handle")
            if isinstance(handle, str) and handle:
                self.state.resumption_handle = handle
                self.state.resumption_handle_at = self._clock()
        go_away = msg.get("goAway") or msg.get("go_away")
        if isinstance(go_away, Mapping):
            self.state.go_away_received = True
            tl = go_away.get("timeLeft") or go_away.get("time_left")
            if tl is not None:
                self.state.go_away_time_left = str(tl)
        tool_cancel = msg.get("toolCallCancellation") or msg.get("tool_call_cancellation")
        if isinstance(tool_cancel, Mapping):
            ids = tool_cancel.get("ids")
            if isinstance(ids, list):
                self.state.cancelled_tool_ids.extend(str(i) for i in ids)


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
    max_fps = 1.0
    audio_rate = 16_000            # native rate
    prefers_crops = False          # frames are a video stream: keep them whole

    def __init__(self, model: str = DEFAULT_MODEL, *, api_key: str | None, base_url: str = DEFAULT_BASE_URL,
                 silence_ms: int | None = 300, proactive_video: bool = False, thinking_level: str | None = None,
                 media_resolution: str | None = "MEDIA_RESOLUTION_LOW", voice: str | None = None,
                 connector: Connector = ws_connect, clock: Callable[[], float] = time.monotonic):
        if not api_key:
            raise ProviderError("No key for Gemini. Add it with: nova key gemini, or set GEMINI_API_KEY.")
        self.model = (model or DEFAULT_MODEL).removeprefix("models/")
        self.name = f"gemini-live:{self.model}"
        self._key = api_key
        self.base_url = base_url
        self.config = LiveSessionConfig(
            input_audio_transcription=True, silence_duration_ms=silence_ms, proactive_video=proactive_video,
            thinking_level=thinking_level, media_resolution=media_resolution, voice=voice or None,
            max_reconnects=1_000_000)
        self._connector = connector
        self._clock = clock
        self.session: GeminiLiveSession | None = None
        self.frames_sent = 0

    def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        self.session = GeminiLiveSession(model=self.model, api_key=self._key, base_url=self.base_url,
                                         config=self.config, system_instruction=system, tools=tools,
                                         connector=self._connector, clock=self._clock)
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
        self.session.send_audio(resample_pcm16(pcm, rate, self.audio_rate), sample_rate=self.audio_rate)

    def send_frame(self, frame: Frame, note: str = "") -> bool:
        ok = self.session.send_frame(frame, wait=False)
        if ok:
            self.frames_sent += 1
        return ok

    def send_text(self, text: str) -> None:
        self.session.send_text(text)

    def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        self.session.send_tool_response([{"id": call_id, "name": name, "response": result}])

    def interrupt(self) -> None:
        if self.session:
            self.session.cancel()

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
