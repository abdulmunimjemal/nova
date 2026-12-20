"""The providers and models setup offers. The first model of a provider is the one that is picked already."""
from __future__ import annotations

import re

PROVIDERS = {
    "openai": {"name": "OpenAI", "line": "GPT models",
               "models": [("gpt-6-luna", "Recommended")]},
    "anthropic": {"name": "Anthropic", "line": "Haiku, Sonnet and Opus",
                  "models": [("claude-haiku-5-5", "Recommended"), ("claude-sonnet-5-5", "Balanced"),
                             ("claude-opus-5-5", "Most capable")]},
    "gemini": {"name": "Google Gemini", "line": "Gemini models",
               "models": [("gemini-3.1-flash-lite", "Recommended")]},
    "openrouter": {"name": "OpenRouter", "line": "Many models, one key",
                   "models": [("google/gemini-3.1-flash-lite", "Recommended")]},
}
# Under "More providers". kind: key (paste a key), signin (the ChatGPT plan), server (any address that speaks the OpenAI API,
# with a key if it needs one: every other company, and a model on this Mac).
MORE_PROVIDERS = {
    "chatgpt": {"name": "ChatGPT plan", "line": "The plan you already pay for, through the Codex app", "kind": "signin",
                "models": [("default", "Recommended")]},
    "openai-compatible": {"name": "Another server", "line": "Any address that speaks the OpenAI API, also on this Mac",
                          "kind": "server", "models": []},
}
ALL_PROVIDERS = {**{k: {**v, "kind": "key"} for k, v in PROVIDERS.items()}, **MORE_PROVIDERS}


def default_model(provider: str) -> str:
    models = ALL_PROVIDERS.get(provider, {}).get("models") or []
    return models[0][0] if models else ""


def provider_kind(provider: str) -> str:
    return ALL_PROVIDERS.get(provider, {}).get("kind", "key")


_WORDS = {"gpt": "GPT", "claude": "", "gemini": "Gemini", "flash": "Flash", "lite": "Lite", "pro": "Pro",
          "haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus", "luna": "Luna", "mini": "Mini", "nano": "Nano"}


def pretty_model(mid: str) -> str:
    """A model id in plain words for setup: "claude-haiku-5-5" -> "Haiku 5.5", "gpt-6-luna" -> "GPT-6 Luna"."""
    if mid == "default":
        return "Your plan's own model"
    base = (mid or "").split("/")[-1]
    if base.startswith("gpt-"):
        parts = base.split("-")
        return " ".join([f"GPT-{parts[1]}"] + [_WORDS.get(p, p.capitalize()) for p in parts[2:]]).strip()
    out, nums = [], []
    for p in base.split("-"):
        if re.fullmatch(r"\d+(\.\d+)?", p):
            nums.append(p)
            continue
        if nums:
            out.append(".".join(nums))
            nums = []
        w = _WORDS.get(p, p.capitalize())
        if w:
            out.append(w)
    if nums:
        out.append(".".join(nums))
    return " ".join(out) or mid


def model_choices(provider: str, found: list[str] | None = None) -> list[dict]:
    """The model list: the curated ones first (default first, with its tag), then the ones the user's key can use."""
    out, seen = [], set()
    for mid, tag in ALL_PROVIDERS.get(provider, {}).get("models") or []:
        out.append({"id": mid, "name": pretty_model(mid), "tag": tag, "recommended": not out})
        seen.add(mid)
    for mid in found or []:
        if mid not in seen:
            out.append({"id": mid, "name": pretty_model(mid), "tag": "", "recommended": False})
            seen.add(mid)
    return out


def settings_patch(choices: dict, now: dict | None = None) -> dict:
    """Flat settings for the provider and model picked in setup. now: the provider settings so far; an address set for one
    provider is not kept for another."""
    p = choices.get("provider") or "anthropic"
    url = choices.get("base_url") if p == "openai-compatible" else (now or {}).get("base_url") if p == (now or {}).get("name") else ""
    return {"provider.name": p, "provider.model": choices.get("model") or default_model(p),
            "provider.base_url": url or ""}
