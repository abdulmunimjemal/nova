"""Settings for everyday conversation and the model's built-in web search (merged into settings.DEFAULTS).

chat.*        how Nova talks when the user is just chatting (style, a short description they can change by voice),
              whether plain conversation skips the heavy screen context (faster replies), and how often plain
              conversation still gets a picture of the screen (chat.screen_every_s: seconds since the model last saw
              it; 0 sends one only when the words are about the screen, decider.see_cut)
web_search.*  the model API's own web search, run on the provider's side (Anthropic's web_search_20260318,
              OpenRouter's web search tool, OpenAI's web_search, Gemini's Google Search grounding): on, on or off
              per provider, how many searches per request, allowed or blocked sites, and where the user is (city level)
"""
from __future__ import annotations

import re
from typing import Any
from novakit.settings.values import on_off

DEFAULT_STYLE = ("Warm, natural and brief, like a friend who works for them: short spoken sentences, a follow-up "
                 "question when it fits, their name now and then, never a list or a lecture.")

DEFAULTS: dict[str, Any] = {
    "chat": {"style": DEFAULT_STYLE, "light_context": True, "screen_every_s": 30},
    "web_search": {"enabled": True, "max_uses": 3, "allowed_domains": [], "blocked_domains": [],
                   # Empty until the location module (novakit/assistant/location.py) fills it from the Mac's
                   # location or time zone, or the user says where they are. country stays empty: the API refuses
                   # some codes (AE among them, checked 2026-12-16), and a refused tool fails the whole request.
                   "user_location": {"city": "", "region": "", "country": "", "timezone": ""},
                   # On or off per provider (only these have a web search on their side; others use the browser).
                   "providers": {"anthropic": True, "openrouter": True, "openai": True, "gemini": True}},
}

# Providers whose API runs a web search on its own side (novakit/brain/providers adapters).
SEARCH_PROVIDERS = tuple(DEFAULTS["web_search"]["providers"])

_GROUPS = tuple(DEFAULTS)
_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?:/[^\s]*)?$")


def owns(key: str) -> bool:
    return key.split(".", 1)[0] in _GROUPS


def _domains(key, value):
    items = value if isinstance(value, list) else re.split(r"\s*(?:,|;|\band\b|\s)\s*", str(value or ""))
    out = []
    for v in items:
        d = str(v or "").strip().lower()
        d = re.sub(r"^https?://", "", d).strip("/")
        if d in ("", "none", "off", "nothing"):
            continue
        if not _DOMAIN.match(d):
            return None, f"'{d}' is not a site name like bbc.com."
        if d not in out:
            out.append(d)
    return out[:20], None


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key == "chat.style":
        s = " ".join(str(value or "").split())
        if s.lower() in ("", "default", "reset", "normal"):
            return DEFAULT_STYLE, None
        if len(s) > 400 or any(ord(c) < 32 for c in s):
            return None, "chat.style must be one short description (up to 400 characters)."
        return s, None
    if key in ("chat.light_context", "web_search.enabled") or key.startswith("web_search.providers."):
        return on_off(key, value)
    if key == "chat.screen_every_s":
        try:
            n = int(float(str(value).lower().replace("seconds", "").replace("s", "").strip() or "x"))
        except (TypeError, ValueError):
            return None, "chat.screen_every_s must be a number of seconds (0 for only when the words are about the screen)."
        return (n, None) if 0 <= n <= 3600 else (None, "chat.screen_every_s must be between 0 and 3600 seconds.")
    if key == "web_search.max_uses":
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            return None, "web_search.max_uses must be a number."
        return (n, None) if 1 <= n <= 10 else (None, "web_search.max_uses must be between 1 and 10.")
    if key in ("web_search.allowed_domains", "web_search.blocked_domains"):
        clean, err = _domains(key, value)
        if err:
            return None, err
        other = "blocked_domains" if key.endswith("allowed_domains") else "allowed_domains"
        if clean and ((current or {}).get("web_search") or {}).get(other):
            return None, f"Clear web_search.{other} first: the search takes allowed or blocked sites, not both."
        return clean, None
    if key.startswith("web_search.user_location."):
        leaf = key.rsplit(".", 1)[-1]
        s = " ".join(str(value or "").split())
        if leaf == "country":
            s = s.upper()
            return (s, None) if re.fullmatch(r"[A-Z]{2}|", s) else (None, "Country must be a two-letter code like AE.")
        if leaf == "timezone":
            return (s, None) if re.fullmatch(r"(?:[A-Za-z_]+/[A-Za-z_+\-]+(?:/[A-Za-z_]+)?)?", s) else \
                (None, "Timezone must look like Europe/London.")
        return (s, None) if len(s) <= 60 and all(ord(c) >= 32 for c in s) else (None, f"{key} is too long.")
    return None, f"{key} cannot be changed this way."


def search_on(settings: dict, vendor: str = "anthropic") -> bool:
    """Web search is on for `vendor`: on overall, on for that provider, and the provider has one."""
    w = (settings or {}).get("web_search") or {}
    if not w.get("enabled", True) or vendor not in SEARCH_PROVIDERS:
        return False
    return bool((w.get("providers") or {}).get(vendor, True))


def web_search_tool(settings: dict, vendor: str = "anthropic") -> dict | None:
    """The server tool in the Anthropic shape, or None when web search is off for `vendor`. The other providers'
    adapters translate it to their own search (wire.normalize keeps it as req["web_search"]). Empty location
    fields are left out; allowed and blocked sites never go together (the API refuses that)."""
    w = (settings or {}).get("web_search") or {}
    if not search_on(settings, vendor):
        return None
    # allowed_callers direct: the model searches itself. The default for this version runs searches from code the
    # model writes (dynamic filtering): slower for a spoken answer, and on the fast model its code passed bad
    # search input, so every search failed with invalid_tool_input (three in a row).
    tool: dict = {"type": "web_search_20260318", "name": "web_search",
                  "max_uses": int(w.get("max_uses") or 3), "allowed_callers": ["direct"]}
    if w.get("allowed_domains"):
        tool["allowed_domains"] = list(w["allowed_domains"])
    elif w.get("blocked_domains"):
        tool["blocked_domains"] = list(w["blocked_domains"])
    loc = {k: v for k, v in (w.get("user_location") or {}).items() if v and k in ("city", "region", "country",
                                                                                 "timezone")}
    if loc:
        tool["user_location"] = {"type": "approximate", **loc}
    return tool
