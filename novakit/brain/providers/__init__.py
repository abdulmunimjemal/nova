"""Swappable model providers for Nova's brain (ported from Freefall src/freefall/providers).

Pick the provider with the `provider` settings block (name, model, background_model, base_url,
effort, think). The default, "anthropic", keeps the brain on the Anthropic SDK exactly as before:
prompt caching, effort and spoken thinking updates are untouched. Every other provider runs through
one adapter behind `CompatClient`, which speaks the same request and stream shapes as the SDK, so
the rest of Nova does not change.

    get_client("openrouter", model="google/gemini-3.1-flash-lite")
    client_for_settings(settings_dict)
"""
from __future__ import annotations

from typing import Any

from . import keys
from .http import ProviderError, check_base_url
from .wire import CompatClient, MissingKey, MissingKeyClient
from novakit.core import paths
from novakit.brain.providers import chat_completions
from novakit.brain.providers import chatgpt
from novakit.brain.providers import demo
from novakit.brain.providers import demo as demo_mod
from novakit.brain.providers import gemini
from novakit.brain.providers import responses
from novakit.settings import models as models_settings
from novakit.settings import screen as screen_settings
from novakit.settings.models import ALIASES  # noqa: F401  (what a provider may also be called)

# Every name a user may pick -> the adapter family (Freefall providers/__init__.py VENDORS).
VENDORS: dict[str, str] = {
    "anthropic": "anthropic",
    "openai": "responses",
    "gemini": "gemini",
    "google": "gemini",
    "openrouter": "chat",
    "openai-compatible": "chat",
    "chatgpt": "chatgpt",
    "codex": "chatgpt",
    "demo": "demo",
}

# Freefall config.py DEFAULT_BASE_URLS.
BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openrouter": "https://openrouter.ai/api/v1",
}

# Freefall BrainLaunch.swift defaultModel. Another server has no default: its address and model must be named.
DEFAULT_MODELS: dict[str, str] = {
    "openrouter": "google/gemini-3.1-flash-lite",
    "openai": "gpt-6-luna",
    "anthropic": "claude-haiku-5-5",
    "gemini": "gemini-3.1-flash-lite",
    "chatgpt": "default",
    "demo": "demo",        # Freefall BrainLaunch.swift: Demo, defaultModel "demo"
}

# OpenRouter routing (provider.sort). "auto": the serving company with the fastest first token (measured:
# gemini-3.1-flash-lite 849 ms with it, 1,680 ms without), except Claude models, which stay on OpenRouter's
# own sticky routing so the prompt cache is hit (chat_completions.route_sort).
DEFAULT_SORT = "auto"

# Providers that need no key (Freefall cli._key_vendor). "demo" is the scripted Demo model (novakit/brain/providers/demo.py).
NO_KEY = {"openai-compatible", "chatgpt", "demo"}


KEEP_OPEN_S = 600       # how long an idle connection to the model is kept: the SDK's default closes it after 5 s, and
                        # opening a new one (TCP and TLS) cost about 240 ms of every turn that came more than 5 s after
                        # the last (measured 21 Dec 2026)


def anthropic_client(**kw):
    """The Anthropic SDK client with its connection kept open between turns (KEEP_OPEN_S)."""
    import anthropic
    import httpx2
    limits = httpx2.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=KEEP_OPEN_S)
    return anthropic.Anthropic(http_client=anthropic.DefaultHttpxClient(limits=limits), **kw)


canonical = models_settings.canonical


def display_name(vendor: str) -> str:
    return keys.VENDOR_NAMES.get(vendor) or {"chatgpt": "your ChatGPT plan", "demo": "the Demo model"}.get(vendor, vendor)


def missing_key(vendor: str) -> MissingKey | None:
    """MissingKey naming the fix when `vendor` needs a key that is not set, else None."""
    if vendor in NO_KEY or keys.api_key(vendor):
        return None
    return MissingKey(vendor, keys.account(vendor), display_name(vendor))


def base_url_for(vendor: str, base_url: str | None = None) -> str:
    url = (base_url or "").strip().rstrip("/") or BASE_URLS.get(vendor, "")
    if url:
        check_base_url(vendor, url)
    return url


def adapter_for(vendor: str, *, base_url: str | None = None, effort: str = "", think: bool = False,
                sort: str | None = None, reasoning: str = ""):
    """`sort` and `reasoning` apply to OpenRouter only: provider.sort (None = the default, latency) and the
    provider.reasoning override (see chat_completions.parse_reasoning)."""
    vendor = canonical(vendor)
    family = VENDORS.get(vendor)
    if family is None:
        raise ValueError(f"unknown provider {vendor!r}; known: {', '.join(sorted(set(VENDORS) - {'google', 'codex'}))}")
    if family == "demo":        # no key to look up, no URL to check
        return demo_mod.DemoAdapter()
    key = keys.api_key(vendor)
    url = base_url_for(vendor, base_url)
    if family == "chat":
        if vendor != "openrouter":
            # No thinking before the first word unless it is asked for; a server that refuses this is asked without it.
            return chat_completions.ChatCompletions(vendor, url, key, think=think, reasoning_effort=effort or ("" if think else "none"))
        return chat_completions.ChatCompletions(vendor, url, key, think=think, reasoning_effort=effort,
                               sort=DEFAULT_SORT if sort is None else sort, reasoning=reasoning)
    if family == "responses":
        # Low by default (provider.effort overrides): at the API default a tool call took 4.5 s to start
        # (gpt-6.2-sol, 17 Dec); a voice assistant needs the first word fast. think on raises it to medium.
        return responses.Responses(url, key, effort=effort or ("medium" if think else "low"))
    if family == "gemini":
        return gemini.Gemini(url, key, thinking="auto" if not think else None)
    if family == "chatgpt":
        return chatgpt.create(paths.DATA, effort=effort or "low")
    raise ValueError(f"{vendor} is served by the SDK, not an adapter")


def get_client(vendor: str, model: str | None = None, base_url: str | None = None, *, effort: str = "",
               think: bool = False, background_model: str | None = None, sort: str | None = None,
               reasoning: str = "") -> Any:
    """A client with `.messages.create/stream` and `.beta.messages.create/stream` for `vendor`.

    Anthropic returns the SDK client itself. Calls through `.stream` use `model`; calls through
    `.create` (compaction, reflection, checks) use `background_model` when set."""
    vendor = canonical(vendor)
    if vendor == "anthropic":
        k = keys.api_key("anthropic")
        if not k:
            try:
                return anthropic_client(**({"base_url": base_url} if base_url else {}))
            except Exception:
                return MissingKeyClient(MissingKey("anthropic", keys.account("anthropic"), "Anthropic"))
        return anthropic_client(api_key=k, **({"base_url": base_url} if base_url else {}))
    if vendor == "demo":      # scripted, no key, no network, never acts: model and base_url do not apply
        return demo.client()
    err = missing_key(vendor)
    if err:
        return MissingKeyClient(err)
    chosen = (model or "").strip() or DEFAULT_MODELS.get(vendor, "")
    if not chosen:
        return MissingKeyClient(_NeedsModel(vendor))
    bg = (background_model or "").strip() or chosen
    return CompatClient(adapter_for(vendor, base_url=base_url, effort=effort, think=think, sort=sort,
                                    reasoning=reasoning),
                        lambda requested: chosen, vendor, bg_model_for=lambda requested: bg)


class _NeedsModel(MissingKey):
    def __init__(self, vendor: str):
        Exception.__init__(self, f"{display_name(vendor)} needs a model name. Set provider.model, for example "
                                 f"by saying: set my model to the one you want.")
        self.vendor, self.env = vendor, ""


def settings_block(settings: dict | None) -> dict:
    p = (settings or {}).get("provider") or {}
    return {"name": canonical(p.get("name") or "anthropic"), "model": p.get("model") or "",
            "background_model": p.get("background_model") or "", "base_url": p.get("base_url") or "",
            "effort": p.get("effort") or "", "think": bool(p.get("think")),
            "sort": _sort_setting(p.get("sort")), "reasoning": str(p.get("reasoning") or "").strip()}


def _sort_setting(v) -> str:
    """provider.sort: auto (the default), latency, throughput, price, or default (OpenRouter's own routing)."""
    s = str(v if v is not None else DEFAULT_SORT).strip().lower()
    return "" if s in ("", "default", "none", "off") else s


def client_for_settings(settings: dict | None) -> tuple[str, Any]:
    """(label, client) for a non-Anthropic provider block; Anthropic is handled by KeyRing."""
    p = settings_block(settings)
    try:
        c = get_client(p["name"], p["model"], p["base_url"] or None, effort=p["effort"], think=p["think"],
                       background_model=p["background_model"], sort=p["sort"], reasoning=p["reasoning"])
    except ValueError as e:      # unknown provider or a refused base URL
        c = MissingKeyClient(_BadSetting(str(e)))
    return p["name"], c


def cache_warmable(vendor: str | None, client: Any) -> bool:
    """True when priming the prompt cache pays off: Anthropic, and Claude models on OpenRouter (cache_control is
    passed through, chat_completions.cache_breakpoints). Others are skipped: OpenAI and Gemini cache on their own,
    but only for minutes, so a warm-up every 50 minutes would be a paid request that keeps nothing warm."""
    v = canonical(vendor or "anthropic")
    if v == "anthropic":
        return True
    if v != "openrouter":
        return False
    try:
        return str(client.conversation_model()).startswith("anthropic/")
    except Exception:
        return False


def is_scripted(name: str | None) -> bool:
    """True for the Demo model, which answers from a script and never acts (Freefall
    BrainLaunch.Provider.scripted)."""
    return canonical(name or "") == "demo"


def provider_after_saving_key(current: str | None, vendor: str) -> str | None:
    """Saving a key while the Demo model is selected selects that key's provider, so Demo never
    silently stays on after the user set up a real model (Freefall ModelChoice.providerAfterSavingKey).
    Any other selection is the user's own choice and is kept: None means "do not change provider.name"."""
    v = canonical(vendor)
    if not is_scripted(current) or v not in VENDORS or v in NO_KEY:
        return None
    return v


class _BadSetting(MissingKey):
    def __init__(self, text: str):
        Exception.__init__(self, f"The model provider setting is not usable: {text}.")
        self.vendor, self.env = "", ""


def background_model(cfg: dict | None) -> str:
    """The model for briefs, checks, reflection and compaction: the background_model setting when one is saved,
    else the provider's fast model (fast_model.model on Anthropic, the provider's default model elsewhere, whose
    clients use provider.background_model anyway)."""
    cfg = cfg or {}
    explicit = str(cfg.get("background_model") or "").strip()
    if explicit:
        return explicit
    vendor = str((cfg.get("provider") or {}).get("name") or "anthropic").strip().lower()
    if vendor == "anthropic":
        return str((cfg.get("fast_model") or {}).get("model") or "").strip() or screen_settings.FAST_MODEL
    return DEFAULT_MODELS.get(vendor) or screen_settings.FAST_MODEL


__all__ = ["VENDORS", "BASE_URLS", "DEFAULT_MODELS", "background_model", "get_client", "cache_warmable", "client_for_settings", "settings_block",
           "missing_key", "canonical", "display_name", "is_scripted", "provider_after_saving_key", "ProviderError", "MissingKey", "keys"]
