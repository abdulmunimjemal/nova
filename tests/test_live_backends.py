"""Live speech-to-speech backends: wire format over a fake WebSocket. No network, no keys, no audio."""
import base64
import json
import queue
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novakit.voice.live import base, enabled, make_backend  # noqa: E402
from novakit.voice.live import gemini as gl  # noqa: E402
from novakit.voice.live import openai as oa  # noqa: E402

FAKE_KEY = "AIzaFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE00"


class FakeWS:
    def __init__(self, url, headers, script=()):
        self.url, self.headers = url, headers
        self.sent = []
        self.inbox = queue.Queue()
        for m in script:
            self.inbox.put(m)
        self.closed = False

    def settimeout(self, t):
        pass

    def send(self, text):
        if self.closed:
            raise ConnectionError("closed")
        self.sent.append(json.loads(text))

    def recv(self):
        m = self.inbox.get(timeout=2)
        if isinstance(m, Exception):
            raise m
        return m if isinstance(m, str) else json.dumps(m)

    def close(self):
        self.closed = True


class Connector:
    """Hands out FakeWS sockets; each new socket gets the next script."""

    def __init__(self, *scripts):
        self.scripts = list(scripts)
        self.sockets = []

    def __call__(self, url, headers):
        ws = FakeWS(url, headers, self.scripts.pop(0) if self.scripts else [{"setupComplete": {}}])
        self.sockets.append(ws)
        return ws


TOOLS = [base.ToolSpec("act", "Run steps", {"type": "object", "additionalProperties": False, "properties": {
    "steps": {"type": "array", "items": {"type": "object", "additionalProperties": False}},
    "app": {"type": ["string", "null"]}}, "required": ["steps"]})]


# ------------------------------------------------------------------ Gemini Live
def test_ws_url_from_rest_base():
    assert gl.build_ws_url() == ("wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage."
                                 "v1beta.GenerativeService.BidiGenerateContent")
    assert gl.build_ws_url("http://localhost:9/v1alpha").startswith("ws://localhost:9/ws/google.ai."
                                                                   "generativelanguage.v1alpha.")


def test_setup_message_matches_freefall():
    cfg = gl.LiveSessionConfig(input_audio_transcription=True, silence_duration_ms=300,
                               media_resolution="MEDIA_RESOLUTION_LOW", voice="Puck")
    m = gl.build_setup_message("gemini-4-live", cfg, system_instruction="be brief", tools=TOOLS,
                               resumption_handle="h1")["setup"]
    assert m["model"] == "models/gemini-4-live"
    assert m["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert m["generationConfig"]["mediaResolution"] == "MEDIA_RESOLUTION_LOW"
    assert m["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Puck"
    assert m["systemInstruction"]["parts"][0]["text"] == "be brief"
    assert m["outputAudioTranscription"] == {} and m["inputAudioTranscription"] == {}
    rt = m["realtimeInputConfig"]
    assert rt["activityHandling"] == "START_OF_ACTIVITY_INTERRUPTS"
    assert rt["automaticActivityDetection"] == {"silenceDurationMs": 300}
    assert m["contextWindowCompression"] == {"slidingWindow": {}}
    assert m["sessionResumption"] == {"handle": "h1"}
    decl = m["tools"][0]["functionDeclarations"][0]
    assert decl["name"] == "act" and "behavior" not in decl
    # Gemini's schema subset: no additionalProperties, nullable instead of a type list.
    assert "additionalProperties" not in json.dumps(decl)
    assert decl["parameters"]["properties"]["app"] == {"type": "string", "nullable": True}


def test_non_blocking_tools_with_deeper_thinking():
    cfg = gl.LiveSessionConfig(thinking_level="medium")
    m = gl.build_setup_message("gemini-4-live", cfg, tools=TOOLS)["setup"]
    assert m["tools"][0]["functionDeclarations"][0]["behavior"] == "NON_BLOCKING"


def test_missing_key_names_the_fix():
    with pytest.raises(base.ProviderError) as e:
        gl.GeminiLiveBackend(api_key=None)
    assert "GEMINI_API_KEY" in str(e.value)
    with pytest.raises(base.ProviderError) as e:
        oa.OpenAIRealtimeBackend(api_key="")
    assert "OPENAI_API_KEY" in str(e.value)


def test_gemini_connect_sends_setup_and_key_in_header_only():
    conn = Connector([{"setupComplete": {}}])
    be = gl.GeminiLiveBackend(api_key=FAKE_KEY, connector=conn)
    be.connect("sys", TOOLS)
    ws = conn.sockets[0]
    assert ws.headers == {"x-goog-api-key": FAKE_KEY}
    assert FAKE_KEY not in ws.url
    assert "setup" in ws.sent[0]
    be.send_audio(b"\x01\x00" * 160, 16000)
    a = ws.sent[-1]["realtimeInput"]["audio"]
    assert a["mimeType"] == "audio/pcm;rate=16000" and base64.b64decode(a["data"]) == b"\x01\x00" * 160


def test_gemini_setup_error_is_scrubbed():
    conn = Connector([{"error": {"status": f"bad key {FAKE_KEY}"}}])
    be = gl.GeminiLiveBackend(api_key=FAKE_KEY, connector=conn)
    with pytest.raises(base.ProviderError) as e:
        be.connect("sys", [])
    assert FAKE_KEY not in str(e.value)


def test_gemini_frame_cap_one_per_second():
    t = [100.0]
    conn = Connector()
    be = gl.GeminiLiveBackend(api_key=FAKE_KEY, connector=conn, clock=lambda: t[0])
    be.connect("s", [])
    f = base.Frame(b"jpg", 10, 10)
    assert be.send_frame(f) is True
    t[0] += 0.5
    assert be.send_frame(f) is False
    t[0] += 0.6
    assert be.send_frame(f) is True
    assert be.session.state.frames_dropped_rate_limit == 1
    assert conn.sockets[0].sent[-1]["realtimeInput"]["video"]["mimeType"] == "image/jpeg"


def test_gemini_rotates_after_go_away_with_resumption_handle():
    first = [{"setupComplete": {}}, {"sessionResumptionUpdate": {"resumable": True, "newHandle": "H9"}},
             {"goAway": {"timeLeft": "5s"}}]
    second = [{"setupComplete": {}}, {"serverContent": {"turnComplete": True}}]
    conn = Connector(first, second)
    be = gl.GeminiLiveBackend(api_key=FAKE_KEY, connector=conn)
    be.connect("s", [])
    ev = be.events()
    # resumption update and goAway produce no events; then the session rotates and keeps going.
    assert next(ev).kind == "turn_complete"
    assert len(conn.sockets) == 2 and conn.sockets[0].closed
    assert conn.sockets[1].sent[0]["setup"]["sessionResumption"] == {"handle": "H9"}
    assert be.reconnects == 1


def test_gemini_drop_without_handle_closes():
    conn = Connector([{"setupComplete": {}}, ConnectionError("closed (1006)")])
    be = gl.GeminiLiveBackend(api_key=FAKE_KEY, connector=conn)
    be.connect("s", [])
    kinds = [e.kind for e in be.events()]
    assert kinds == ["error", "closed"]


def test_gemini_events_parse():
    pcm = b"\x00\x10" * 10
    msgs = [{"setupComplete": {}},
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "see", "args": {"find": "x"}}]}},
            {"toolCallCancellation": {"ids": ["c1"]}},
            {"serverContent": {"inputTranscription": {"text": "open mail", "finished": True}}},
            {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"data": base64.b64encode(pcm).decode()}},
                                                         {"text": "thinking", "thought": True}]},
                               "outputTranscription": {"text": "Sure."}}},
            {"serverContent": {"interrupted": True, "outputTranscription": {"text": "tail"}}},
            {"serverContent": {"turnComplete": True}},
            {"usageMetadata": {"promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 7}],
                               "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 3}]}},
            ConnectionError("closed")]
    conn = Connector(msgs)
    be = gl.GeminiLiveBackend(api_key=FAKE_KEY, connector=conn)
    be.connect("s", [])
    evs = list(be.events())
    kinds = [e.kind for e in evs]
    assert kinds == ["tool_call", "tool_cancel", "transcript_in", "audio_out", "transcript_out", "interrupted",
                     "turn_complete", "usage", "error", "closed"]
    assert evs[0].call_id == "c1" and evs[0].args == {"find": "x"}
    assert evs[2].final and evs[2].text == "open mail"
    assert evs[3].audio == pcm and evs[3].rate == 24000
    assert evs[4].text == "Sure."          # the thought part is never shown, the interrupted tail is dropped
    assert evs[7].usage.in_audio == 7 and evs[7].usage.out_audio == 3


def test_gemini_tool_response_shape():
    conn = Connector()
    be = gl.GeminiLiveBackend(api_key=FAKE_KEY, connector=conn)
    be.connect("s", [])
    be.send_tool_result("c1", "see", {"ok": True})
    assert conn.sockets[0].sent[-1] == {"toolResponse": {"functionResponses": [
        {"id": "c1", "name": "see", "response": {"ok": True}}]}}


# ------------------------------------------------------------------ OpenAI Realtime
def test_openai_session_update():
    be = oa.OpenAIRealtimeBackend(api_key="sk-fake-000000000000000000000", voice="marin")
    s = be.session_update("sys", TOOLS)["session"]
    assert be.url() == "wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1"
    assert s["output_modalities"] == ["audio"]
    assert s["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": 24000}
    td = s["audio"]["input"]["turn_detection"]
    assert td == {"type": "server_vad", "silence_duration_ms": 300, "create_response": True, "interrupt_response": True}
    assert s["audio"]["input"]["transcription"] == {"model": "gpt-4o-mini-transcribe"}
    assert s["audio"]["output"]["voice"] == "marin"
    assert s["tools"][0]["type"] == "function" and s["tool_choice"] == "auto"


def test_openai_text_mode_when_not_speaking():
    be = oa.OpenAIRealtimeBackend(api_key="sk-fake-000000000000000000000", speak=False)
    s = be.session_update("sys", [])["session"]
    assert s["output_modalities"] == ["text"] and "output" not in s["audio"]


def test_openai_frames_keep_two_images_and_crops():
    conn = Connector()
    be = oa.OpenAIRealtimeBackend(api_key="sk-fake-000000000000000000000", connector=conn)
    be.connect("s", [])
    ws = conn.sockets[0]
    assert ws.headers["Authorization"].startswith("Bearer ")
    crop = base.Frame(b"c", 5, 5, meta={"crop": [0, 0, 5, 5]})
    assert be.send_frame(crop) is False            # no full screen yet
    full = base.Frame(b"f", 10, 10)
    assert be.send_frame(full) and be.prefers_crops
    assert be.send_frame(crop, "Screen update") is True
    assert not be.prefers_crops                   # chain full+crop fills keep_images
    assert be.send_frame(full)                    # rebase: the crop then the old full go
    deletes = [m["item_id"] for m in ws.sent if m["type"] == "conversation.item.delete"]
    assert deletes == ["img_000002", "img_000001"]
    items = [m for m in ws.sent if m["type"] == "conversation.item.create"]
    assert items[1]["item"]["content"][0] == {"type": "input_text", "text": "Screen update"}


def test_openai_events_parse():
    pcm = b"\x00\x01" * 4
    msgs = [{"type": "input_audio_buffer.speech_started"},
            {"type": "conversation.item.input_audio_transcription.completed", "transcript": "hi"},
            {"type": "response.output_audio.delta", "delta": base64.b64encode(pcm).decode()},
            {"type": "response.output_audio_transcript.delta", "delta": "Hello"},
            {"type": "response.output_item.done", "item": {"type": "function_call", "status": "incomplete",
                                                          "call_id": "x", "name": "act", "arguments": "{}"}},
            {"type": "response.output_item.done", "item": {"type": "function_call", "status": "completed",
                                                          "call_id": "c2", "name": "check",
                                                          "arguments": "{\"question\": \"done?\"}"}},
            {"type": "response.done", "response": {"status": "cancelled",
                                                   "usage": {"input_tokens": 5, "output_tokens": 2}}},
            {"type": "error", "error": {"code": "bad"}}, ConnectionError("closed")]
    conn = Connector(msgs)
    be = oa.OpenAIRealtimeBackend(api_key="sk-fake-000000000000000000000", connector=conn)
    be.connect("s", [])
    evs = list(be.events())
    assert [e.kind for e in evs] == ["activity", "transcript_in", "audio_out", "transcript_out", "tool_call",
                                     "interrupted", "usage", "turn_complete", "error", "error", "closed"]
    tc = evs[4]
    assert tc.call_id == "c2" and tc.args == {"question": "done?"}
    assert evs[6].usage.in_text == 5


def test_openai_tool_result_and_text():
    conn = Connector()
    be = oa.OpenAIRealtimeBackend(api_key="sk-fake-000000000000000000000", connector=conn)
    be.connect("s", [])
    be.send_tool_result("c2", "check", {"ok": True})
    ws = conn.sockets[0]
    assert ws.sent[-2]["item"] == {"type": "function_call_output", "call_id": "c2", "output": "{\"ok\": true}"}
    assert ws.sent[-1] == {"type": "response.create"}
    be.send_audio(b"\x00\x00" * 160, 16000)       # 10 ms at 16 kHz -> 240 samples at 24 kHz
    assert len(base64.b64decode(ws.sent[-1]["audio"])) == 480


# ------------------------------------------------------------------ helpers
def test_resample_and_voiced():
    tone = (np.sin(np.linspace(0, 200, 16000)) * 8000).astype("<i2").tobytes()
    out = base.resample_pcm16(tone, 16000, 24000)
    assert len(out) == 24000 * 2
    assert base.voiced(tone) and not base.voiced(b"\x00\x00" * 2400)
    assert base.resample_pcm16(tone, 24000, 24000) is tone


def test_scrub_hides_keys():
    s = base.scrub(f"failed Bearer sk-abcdefghijklmnop key={FAKE_KEY} {FAKE_KEY}", (FAKE_KEY,))
    assert FAKE_KEY not in s and "sk-abcdefghijklmnop" not in s


def test_make_backend_uses_settings_and_key_fn():
    conn = Connector()
    seen = []

    def key_fn(vendor):
        seen.append(vendor)
        return FAKE_KEY
    be = make_backend({"provider": "gemini", "model": "", "voice": "Kore", "silence_ms": 400}, key_fn=key_fn,
                      connector=conn)
    assert be.name == "gemini-live:gemini-4-live" and seen == ["gemini"]
    assert be.config.silence_duration_ms == 400 and be.config.voice == "Kore"
    be2 = make_backend({"provider": "openai", "speak": False}, key_fn=lambda v: "sk-fake-0000000000000000",
                       connector=conn)
    assert be2.name == "openai-realtime:gpt-realtime-2.1" and be2.speak is False
    with pytest.raises(ValueError):
        make_backend({"provider": "off"}, key_fn=key_fn)
    with pytest.raises(base.ProviderError):
        make_backend({"provider": "openai"}, key_fn=lambda v: None)


def test_enabled_reads_settings():
    assert not enabled({"live": {"provider": "off"}})
    assert enabled({"live": {"provider": "gemini"}})
    assert not enabled({})


def test_live_settings_validation(tmp_path):
    from novakit.settings import DEFAULTS, Settings, _validate
    assert DEFAULTS["live"]["provider"] == "off"
    assert _validate("live.provider", "Gemini Live")[1] is not None
    assert _validate("live.provider", "realtime") == ("openai", None)
    assert _validate("live.provider", "gemini-live") == ("gemini", None)
    assert _validate("live.silence_ms", "500") == (500, None)
    assert _validate("live.silence_ms", 50)[1]
    assert _validate("live.speak", "off") == (False, None)
    assert _validate("live.voice", "") == ("", None)
    assert _validate("live.model", "gpt-realtime-2.1-mini") == ("gpt-realtime-2.1-mini", None)
    assert _validate("live.base_url", "http://evil.example")[1]
    s = Settings(tmp_path / "s.json")
    assert s.get()["live"]["provider"] == "off"


# ------------------------------------------------- services that speak the OpenAI Realtime protocol
OA_KEY = "sk-" + "f" * 30


def test_xai_flavor_wire_format():
    con = Connector([{"type": "response.function_call_arguments.done", "name": "act", "call_id": "c1",
                      "arguments": '{"steps": []}'},
                     {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x00\x01").decode()}])
    be = make_backend({"provider": "xai", "silence_ms": 400}, key_fn=lambda v: OA_KEY if v == "xai" else None,
                      connector=con)
    assert isinstance(be, oa.XAIRealtimeBackend) and be.model == "grok-voice-3.0"
    be.connect("sys", TOOLS)
    ws = con.sockets[0]
    assert ws.url == "wss://api.x.ai/v1/realtime?model=grok-voice-3.0"
    assert ws.headers == {"Authorization": f"Bearer {OA_KEY}"}
    sess = ws.sent[0]["session"]
    assert sess["turn_detection"] == {"type": "server_vad", "silence_duration_ms": 400}
    assert sess["audio"]["input"]["transcription"] == {"model": "grok-transcribe"} and "type" not in sess
    assert be.send_frame(base.Frame(b"jpg", 10, 10)) is False             # no image input documented
    it = be.events()
    call = next(it)
    assert call.kind == "tool_call" and call.name == "act" and call.args == {"steps": []} and call.call_id == "c1"
    assert next(it).kind == "audio_out"


def test_azure_flavor_wire_format():
    con = Connector([{"type": "response.audio.delta", "delta": base64.b64encode(b"\x00\x01").decode()},
                     {"type": "response.audio_transcript.delta", "delta": "hi"}])
    be = make_backend({"provider": "azure", "base_url": "https://acme.services.ai.azure.com"},
                      key_fn=lambda v: OA_KEY if v == "azure" else None, connector=con)
    be.connect("sys", TOOLS)
    ws = con.sockets[0]
    assert ws.url == ("wss://acme.services.ai.azure.com/voice-live/realtime?api-version="
                      f"{oa.AZURE_API_VERSION}&model=gpt-realtime-2.1")
    assert ws.headers == {"api-key": OA_KEY}
    sess = ws.sent[0]["session"]
    assert sess["input_audio_format"] == "pcm16" and sess["modalities"] == ["text", "audio"]
    assert sess["turn_detection"]["type"] == "server_vad" and "audio" not in sess
    it = be.events()
    assert next(it).kind == "audio_out" and next(it).text == "hi"
    with pytest.raises(base.ProviderError, match="resource address"):
        make_backend({"provider": "azure"}, key_fn=lambda v: OA_KEY, connector=con)


def test_compatible_flavor_needs_address_model_and_key():
    con = Connector([])
    be = make_backend({"provider": "compatible", "base_url": "https://voice.example.com/v1", "model": "rt-1"},
                      key_fn=lambda v: OA_KEY if v == "live-compatible" else None, connector=con)
    be.connect("sys", TOOLS)
    assert con.sockets[0].url == "wss://voice.example.com/v1/realtime?model=rt-1"
    assert con.sockets[0].sent[0]["session"]["type"] == "realtime"           # the GA shape, as OpenAI
    with pytest.raises(base.ProviderError, match="address and model"):
        make_backend({"provider": "compatible"}, key_fn=lambda v: OA_KEY, connector=con)
    with pytest.raises(base.ProviderError, match="No key"):
        make_backend({"provider": "compatible", "base_url": "https://v.example.com", "model": "m"},
                     key_fn=lambda v: None, connector=con)


def test_new_live_providers_in_settings(tmp_path):
    from novakit.settings import Settings
    s = Settings(tmp_path / "s.json")
    for p in ("xai", "azure", "compatible"):
        assert s.update({"live.provider": p}).startswith("Changed"), p
    assert s.update({"live.provider": "ultravox"}).startswith("Nothing changed")
