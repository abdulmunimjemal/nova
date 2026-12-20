"""OpenAI Realtime backend (gpt-realtime-2.1), synchronous port of Freefall live/openai.py, plus the other
services that speak the same protocol (set with live.provider compatible, live.base_url and live.model):

  XAIRealtimeBackend        xAI Grok Voice (wss://api.x.ai/v1/realtime): "compatible with the OpenAI Realtime
                            API"; voice and turn_detection sit at the top of the session, function calls arrive
                            as response.function_call_arguments.done, no image input is documented.
  AzureVoiceLiveBackend     Azure Voice Live (wss://<resource>.services.ai.azure.com/voice-live/realtime): the
                            Azure OpenAI Realtime events, an api-key header, api-version and model in the query,
                            and the flat session shape (modalities, input_audio_format, turn_detection).
  CompatibleRealtimeBackend any other server that speaks OpenAI Realtime: the user's base URL, model and key.


One persistent WebSocket with server VAD (barge-in cancels the reply), audio in at 24 kHz, screen frames
as still `input_image` conversation items, and function calling. Realtime has no video input, so every
frame is a separate image item that stays in the context: changed regions are sent when they are small
and old image items are deleted so the context does not fill up (keep_images = 2).
"""
from __future__ import annotations

import base64
import json
import threading
from typing import Any, Iterator, Sequence
from urllib.parse import urlencode

from .base import (Connector, Frame, LiveEvent, ProviderError, ToolSpec, Usage, resample_pcm16, scrub,
                   ws_connect)

DEFAULT_MODEL = "gpt-realtime-2.1"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
XAI_MODEL, XAI_BASE_URL = "grok-voice-3.0", "https://api.x.ai/v1"
AZURE_API_VERSION = "2026-04-10"


def usage_from(u: dict[str, Any]) -> Usage:
    i = u.get("input_token_details") or {}
    o = u.get("output_token_details") or {}
    out = Usage(in_text=int(i.get("text_tokens") or 0), in_audio=int(i.get("audio_tokens") or 0),
                in_image=int(i.get("image_tokens") or 0), out_text=int(o.get("text_tokens") or 0),
                out_audio=int(o.get("audio_tokens") or 0))
    if not i and u.get("input_tokens"):
        out.in_text = int(u["input_tokens"])
    if not o and u.get("output_tokens"):
        out.out_text = int(u["output_tokens"])
    return out


class OpenAIRealtimeBackend:
    max_fps = 0.5           # every image is a separate item billed on each reply
    audio_rate = 24_000
    prefers_crops = True
    keep_images = 2
    vendor = "openai"
    function_call_event = "response.output_item.done"

    def __init__(self, model: str = DEFAULT_MODEL, *, api_key: str | None, base_url: str = DEFAULT_BASE_URL,
                 silence_ms: int = 300, speak: bool = True, transcribe: str | None = "gpt-4o-mini-transcribe",
                 voice: str | None = None, connector: Connector = ws_connect):
        if not api_key:
            raise ProviderError("No key for OpenAI. Add it with: nova key openai, or set OPENAI_API_KEY.")
        self.model = model or DEFAULT_MODEL
        self.name = f"{self.vendor}-realtime:{self.model}"
        self._key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.silence_ms = silence_ms
        self.speak = speak
        self.transcribe = transcribe
        self.voice = voice or None
        self._connector = connector
        self._ws = None
        self._lock = threading.Lock()
        self._images: list[str] = []
        self._crops_since_full = 0
        self._seq = 0
        self.frames_sent = 0
        self.reconnects = 0

    supports_images = True   # screen frames as input_image items

    def url(self) -> str:
        return _wss(self.base_url) + "/realtime?" + urlencode({"model": self.model})

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self._key}"}

    def session_update(self, system: str, tools: Sequence[ToolSpec]) -> dict:
        audio_in: dict[str, Any] = {
            "format": {"type": "audio/pcm", "rate": 24000},
            "turn_detection": {"type": "server_vad", "silence_duration_ms": self.silence_ms,
                               "create_response": True, "interrupt_response": True},
        }
        if self.transcribe:
            audio_in["transcription"] = {"model": self.transcribe}
        audio: dict[str, Any] = {"input": audio_in}
        if self.speak:
            audio["output"] = {"format": {"type": "audio/pcm", "rate": 24000}}
            if self.voice:
                audio["output"]["voice"] = self.voice
        session: dict[str, Any] = {
            "type": "realtime",
            "instructions": system,
            "output_modalities": ["audio"] if self.speak else ["text"],
            "audio": audio,
            "tools": [{"type": "function", "name": t.name, "description": t.description,
                       "parameters": t.parameters} for t in tools],
            "tool_choice": "auto",
        }
        return {"type": "session.update", "session": session}

    def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        self._ws = self._connector(self.url(), self.headers())
        self._send(self.session_update(system, tools))
        self._images.clear()
        self._crops_since_full = 0
        self.prefers_crops = False      # no full screen in the new conversation yet

    def _send(self, payload: dict) -> None:
        ws = self._ws
        if ws is None:
            raise ProviderError("Realtime WebSocket is not connected")
        with self._lock:
            try:
                ws.send(json.dumps(payload))
            except ConnectionError as e:
                raise ProviderError(f"Realtime send failed: {scrub(str(e), (self._key,))}") from None

    def send_audio(self, pcm: bytes, rate: int) -> None:
        self._send({"type": "input_audio_buffer.append",
                    "audio": base64.b64encode(resample_pcm16(pcm, rate, 24000)).decode()})

    def image_content(self, frame: Frame) -> dict:
        return {"type": "input_image", "image_url": frame.data_url()}

    def send_frame(self, frame: Frame, note: str = "") -> bool:
        if not self.supports_images:
            return False
        crop = "crop" in frame.meta
        if crop and (not self._images or not self.prefers_crops):
            return False
        self._seq += 1
        item_id = f"img_{self._seq:06d}"
        content = [self.image_content(frame)]
        if note:
            content.insert(0, {"type": "input_text", "text": note})
        self._send({"type": "conversation.item.create",
                    "item": {"id": item_id, "type": "message", "role": "user", "content": content}})
        # Crops are relative to the previous update. Keep the whole chain from its full screen, then
        # replace it with a fresh full screen.
        rebase = self._crops_since_full > 0 and not crop
        while self._images and (rebase or len(self._images) >= self.keep_images):
            index = -1 if rebase else 0     # retire dependent crops before their base
            self._send({"type": "conversation.item.delete", "item_id": self._images[index]})
            self._images.pop(index)
        self._images.append(item_id)
        self._crops_since_full = self._crops_since_full + 1 if crop else 0
        self.prefers_crops = self._crops_since_full + 1 < self.keep_images
        self.frames_sent += 1
        return True

    def send_text(self, text: str) -> None:
        self._send({"type": "conversation.item.create",
                    "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}})
        self._send({"type": "response.create"})

    def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        self._send({"type": "conversation.item.create",
                    "item": {"type": "function_call_output", "call_id": call_id, "output": json.dumps(result)}})
        self._send({"type": "response.create"})

    def interrupt(self) -> None:
        try:
            self._send({"type": "response.cancel"})
        except ProviderError:
            pass

    def events(self) -> Iterator[LiveEvent]:
        while True:
            ws = self._ws
            if ws is None:
                yield LiveEvent("closed")
                return
            try:
                ev = json.loads(ws.recv())
            except (ConnectionError, TimeoutError) as exc:
                yield LiveEvent("error", text=scrub(str(exc), (self._key,)))
                yield LiveEvent("closed")
                return
            except ValueError:
                continue
            kind = ev.get("type", "")
            # The beta names (response.audio.delta, ...) are what Azure Voice Live and some compatible servers send.
            if kind in ("response.output_text.delta", "response.output_audio_transcript.delta",
                        "response.text.delta", "response.audio_transcript.delta"):
                yield LiveEvent("transcript_out", text=ev.get("delta", ""))
            elif kind in ("response.output_audio.delta", "response.audio.delta"):
                yield LiveEvent("audio_out", audio=base64.b64decode(ev.get("delta", "")), rate=24_000)
            elif kind == "conversation.item.input_audio_transcription.delta":
                yield LiveEvent("transcript_in", text=ev.get("delta", ""))
            elif kind == "conversation.item.input_audio_transcription.completed":
                yield LiveEvent("transcript_in", text=ev.get("transcript", ""), final=True)
            elif kind == "input_audio_buffer.speech_started":
                yield LiveEvent("activity", active=True)
            elif kind == "input_audio_buffer.speech_stopped":
                yield LiveEvent("activity", active=False)
            elif kind == self.function_call_event == "response.function_call_arguments.done":
                try:
                    args = json.loads(ev.get("arguments") or "{}")
                except ValueError:
                    args = {"_raw": ev.get("arguments")}
                yield LiveEvent("tool_call", call_id=ev.get("call_id", ""), name=ev.get("name", ""),
                                args=args if isinstance(args, dict) else {"_raw": args})
            elif kind == self.function_call_event:
                item = ev.get("item") or {}
                # The argument stream can end even when the call is interrupted.
                if item.get("type") != "function_call" or item.get("status") != "completed":
                    continue
                try:
                    args = json.loads(item.get("arguments") or "{}")
                except ValueError:
                    args = {"_raw": item.get("arguments")}
                yield LiveEvent("tool_call", call_id=item.get("call_id", ""), name=item.get("name", ""),
                                args=args if isinstance(args, dict) else {"_raw": args})
            elif kind == "response.done":
                resp = ev.get("response") or {}
                if resp.get("status") == "cancelled":
                    yield LiveEvent("interrupted")
                if resp.get("usage"):
                    yield LiveEvent("usage", usage=usage_from(resp["usage"]))
                yield LiveEvent("turn_complete")
            elif kind == "error":
                err = ev.get("error") or {}
                yield LiveEvent("error", text=scrub(str(err.get("code") or err.get("message") or "error"),
                                                    (self._key,)))

    def close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass


def _wss(base_url: str) -> str:
    u = base_url.rstrip("/")
    return u.replace("https://", "wss://", 1) if u.startswith("https://") else u


class XAIRealtimeBackend(OpenAIRealtimeBackend):
    """xAI Grok Voice. Source: https://docs.x.ai/docs/guides/voice/agent."""
    vendor = "xai"
    function_call_event = "response.function_call_arguments.done"
    supports_images = False          # the docs show text and audio input only
    max_fps = 0.05

    def __init__(self, model: str = XAI_MODEL, *, api_key: str | None, base_url: str = XAI_BASE_URL, **kw):
        if not api_key:
            raise ProviderError("No key for xAI. Add it in Settings, or with: nova key xai.")
        kw.setdefault("transcribe", "grok-transcribe")
        super().__init__(model or XAI_MODEL, api_key=api_key, base_url=base_url or XAI_BASE_URL, **kw)

    def session_update(self, system: str, tools: Sequence[ToolSpec]) -> dict:
        audio_in: dict[str, Any] = {"format": {"type": "audio/pcm", "rate": 24000}}
        if self.transcribe:
            audio_in["transcription"] = {"model": self.transcribe}
        session: dict[str, Any] = {
            "instructions": system,
            "turn_detection": {"type": "server_vad", "silence_duration_ms": self.silence_ms},
            "audio": {"input": audio_in, "output": {"format": {"type": "audio/pcm", "rate": 24000}}},
            "tools": [{"type": "function", "name": t.name, "description": t.description,
                       "parameters": t.parameters} for t in tools],
        }
        if self.voice:
            session["voice"] = self.voice
        return {"type": "session.update", "session": session}


class AzureVoiceLiveBackend(OpenAIRealtimeBackend):
    """Azure Voice Live. Source: https://learn.microsoft.com/en-us/azure/ai-services/speech-service/voice-live-how-to.
    base_url is the user's resource, e.g. https://NAME.services.ai.azure.com."""
    vendor = "azure"
    api_version = AZURE_API_VERSION

    def __init__(self, model: str = DEFAULT_MODEL, *, api_key: str | None, base_url: str = "", **kw):
        if not api_key:
            raise ProviderError("No key for Azure Voice Live. Add it in Settings > Live voice.")
        if not base_url:
            raise ProviderError("Azure Voice Live needs your resource address (https://NAME.services.ai.azure.com).")
        kw.setdefault("transcribe", "azure-speech")
        super().__init__(model or DEFAULT_MODEL, api_key=api_key, base_url=base_url, **kw)
        self.supports_images = not self.model.startswith("microsoft-")   # flash-1 takes no images

    def url(self) -> str:
        return _wss(self.base_url) + "/voice-live/realtime?" + urlencode({"api-version": self.api_version,
                                                                          "model": self.model})

    def headers(self) -> dict:
        return {"api-key": self._key}

    def session_update(self, system: str, tools: Sequence[ToolSpec]) -> dict:
        session: dict[str, Any] = {
            "instructions": system,
            "modalities": ["text", "audio"] if self.speak else ["text"],
            "input_audio_format": "pcm16",
            "output_audio_format": "pcm16",
            "turn_detection": {"type": "server_vad", "silence_duration_ms": self.silence_ms,
                               "create_response": True},
            "tools": [{"type": "function", "name": t.name, "description": t.description,
                       "parameters": t.parameters} for t in tools],
            "tool_choice": "auto",
        }
        if self.transcribe:
            session["input_audio_transcription"] = {"model": self.transcribe}
        if self.voice:
            session["voice"] = ({"name": self.voice, "type": "azure-standard"} if "-" in self.voice
                                else self.voice)
        return {"type": "session.update", "session": session}


class CompatibleRealtimeBackend(OpenAIRealtimeBackend):
    """Any server that speaks the OpenAI Realtime protocol, at the user's own base URL with their own model and key."""
    vendor = "compatible"

    def __init__(self, model: str = "", *, api_key: str | None, base_url: str = "", **kw):
        if not base_url or not model:
            raise ProviderError("An OpenAI Realtime compatible service needs its address and model name.")
        if not api_key:
            raise ProviderError("No key for the live voice service. Add it in Settings > Live voice.")
        super().__init__(model, api_key=api_key, base_url=base_url, **kw)


FLAVORS = {"openai": OpenAIRealtimeBackend, "xai": XAIRealtimeBackend, "azure": AzureVoiceLiveBackend,
           "compatible": CompatibleRealtimeBackend}


def create(model: str, *, api_key: str | None, base_url: str = "", flavor: str = "openai",
           **kw) -> OpenAIRealtimeBackend:
    cls = FLAVORS[flavor]
    if cls is OpenAIRealtimeBackend:
        return cls(model or DEFAULT_MODEL, api_key=api_key, base_url=base_url or DEFAULT_BASE_URL, **kw)
    return cls(model, api_key=api_key, base_url=base_url, **kw)
