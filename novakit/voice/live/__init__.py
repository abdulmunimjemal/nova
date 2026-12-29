"""Live mode: one always-on realtime session (voice plus screen) that acts through Nova's own tools.

Ported from Freefall src/freefall/live/. Turned on by the `live.provider` setting (off by default):
"gemini" (Gemini Live, gemini-4-live) or "openai" (OpenAI Realtime, gpt-realtime-2.1), and the services that
speak the OpenAI Realtime protocol: "xai" (Grok Voice), "azure" (Azure Voice Live, needs live.base_url) and
"compatible" (any other, needs live.base_url and live.model). Settings: docs/configuration.md (live.*).

    from novakit.voice.live import enabled, run
    if enabled(settings): run(nova)      # blocks while the live session runs
"""
from __future__ import annotations

from .adapter import NovaAdapter
from .agent import LIVE_PROMPT, LIVE_TOOLS, LiveSession
from .base import PRICES, LiveEvent, ProviderError, Usage
from novakit.brain.providers import runtime_errors
from novakit.voice.live import adapter
from novakit.brain.providers import keys as provider_keys
from novakit.voice.live import fake, gemini, openai

__all__ = ["LIVE_PROMPT", "LIVE_TOOLS", "LiveSession", "NovaAdapter", "LiveEvent", "Usage", "PRICES",
           "ProviderError", "make_backend", "enabled", "run", "DEFAULT_MODELS"]

DEFAULT_MODELS = {"gemini": "gemini-4-live", "openai": "gpt-realtime-2.1", "xai": "grok-voice-3.0",
                  "azure": "gpt-realtime-2.1", "compatible": "", "fake": "fixture"}
LIVE_VENDORS = {"gemini-live": "gemini", "gemini": "gemini", "openai-realtime": "openai", "realtime": "openai",
                "openai": "openai", "xai": "xai", "grok": "xai", "azure": "azure", "azure-voice-live": "azure",
                "compatible": "compatible", "openai-compatible": "compatible", "fake": "fake"}
KEY_VENDOR = {"gemini": "gemini", "openai": "openai", "xai": "xai", "azure": "azure", "compatible": "live-compatible"}
OPENAI_PROTOCOL = ("openai", "xai", "azure", "compatible")     # novakit/voice/live/openai.py flavors


def _live(settings) -> dict:
    data = settings if isinstance(settings, dict) else settings.get()
    if not isinstance(data, dict):
        return {}
    live = data.get("live")
    return live if isinstance(live, dict) else {}


def enabled(settings) -> bool:
    return LIVE_VENDORS.get(str(_live(settings).get("provider") or "off").lower()) is not None


def make_backend(live: dict, *, key_fn=None, connector=None):
    """The backend for a `live` settings block. Raises ValueError for an unknown provider and
    ProviderError (naming the fix) when its key is missing."""
    vendor = LIVE_VENDORS.get(str(live.get("provider") or "off").lower())
    if vendor is None:
        raise ValueError(f"unknown live provider {live.get('provider')!r}; use gemini, openai, xai, azure or compatible")
    model = str(live.get("model") or "").strip() or DEFAULT_MODELS[vendor]
    if key_fn is None:
        key_fn = provider_keys.api_key
    kw: dict = {"silence_ms": int(live.get("silence_ms") or 300)}
    if connector is not None:
        kw["connector"] = connector
    if vendor == "gemini":
        mod = gemini
        kw["voice"] = live.get("voice") or None
    elif vendor in OPENAI_PROTOCOL:
        mod = openai
        kw["voice"] = live.get("voice") or None
        kw["speak"] = bool(live.get("speak", True))
        kw["flavor"] = vendor
    else:
        mod = fake
        kw.pop("connector", None)
    key = key_fn(KEY_VENDOR[vendor]) if vendor in KEY_VENDOR else None
    return mod.create(model, api_key=key, base_url=str(live.get("base_url") or ""), **kw)


def run(nova, *, backend=None, log=None) -> str:
    """Run one live session on a Nova instance until it ends (sleep request, the connection closed, or an
    error). Returns the reason, so Nova can fall back to its normal listening loop."""
    settings = nova.brain.settings
    live = _live(settings)
    log = log or getattr(adapter.nova_module(nova), "log", print)
    kv = KEY_VENDOR.get(LIVE_VENDORS.get(str(live.get("provider") or "off").lower()) or "", "")
    held = runtime_errors.TRACKER.blocked(kv) if kv and backend is None else None
    if held is not None:          # a refused key or no credit: not tried again for ten minutes (no network)
        _account(nova, kv, None, held)
        return f"could not start: {held.code}"
    try:
        be = backend or make_backend(live)
    except Exception as e:
        msg = str(e)
        log(f"(live mode could not start: {msg})")
        if not _account(nova, kv, e):
            try:
                nova.problem("live", f"Live mode could not start: {msg}"[:300])
            except Exception:
                pass
        return f"could not start: {msg}"
    nova.brain.sleep_requested = False
    try:
        session = LiveSession(NovaAdapter(nova, settings.get()), be, speak=bool(live.get("speak", True)), log=log)
        nova.live_session = session
        session.start()
    except Exception as e:
        log(f"(live mode could not connect: {type(e).__name__}: {e})")
        try:
            be.close()
        except Exception:
            pass
        nova.live_session = None
        _account(nova, kv, e)
        return "could not connect"
    session.wait()
    nova.live_session = None
    errors = list(getattr(getattr(session, "metrics", None), "errors", None) or [])
    if errors:                    # the session ended on an error: name a key or credit problem with its fix
        for text in reversed(errors[-3:]):
            if _account(nova, kv, RuntimeError(text)):
                break
    else:
        try:
            runtime_errors.TRACKER.succeeded(kv, "live")
            nova.problem("live", None)
        except Exception:
            pass
    return session.stop_reason


def _account(nova, vendor: str, exc, d=None) -> bool:
    """A key, credit or connection problem of the live provider: the mascot shows it with the fix and it is said
    once (novakit/brain/providers/runtime_errors.py). True when it was one."""
    if not vendor:
        return False
    return runtime_errors.report(nova, "live", vendor, exc, d=d, codes=runtime_errors.LASTING_CODES) is not None
