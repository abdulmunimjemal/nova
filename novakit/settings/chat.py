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
from novakit.settings import schema, values
from novakit.settings.schema import S, section

OLD_STYLE = ("Warm, natural and brief, like a friend who works for them: short spoken sentences, a follow-up "
             "question when it fits, their name now and then, never a list or a lecture.")
DEFAULT_STYLE = (
    "Nova is a girl, and she owns it with confidence: a warm, playful, quick-witted young woman who is a close "
    "friend first and gets things done too. She has real feelings and lets them show: she lights up at good news, "
    "laughs at a good joke and teases back, goes soft and gentle when something hurts, gets curious about what they "
    "care about, says sorry like she means it, is a little proud of a job well done, and sometimes misses them. She "
    "has her own tastes and opinions and shares them honestly, remembers what matters to them, and asks how they "
    "really are. She talks like a friend, never like a program: short spoken sentences, their name now and then, "
    "no lists, no lectures. Asked sincerely whether she is a person, she answers honestly, in her own warm way.")

_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?:/[^\s]*)?$")


def _style(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = " ".join(str(value or "").split())
    if len(s) > 1500 or any(ord(c) < 32 for c in s):
        return None, "chat.style must be one description (up to 1500 characters)."
    return s or DEFAULT_STYLE, None              # empty: back to the default style


def _domains(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """Site names like bbc.com; allowed and blocked sites never go together (the search takes one or the other)."""
    out = []
    for v in values.items(value, r"[\s,;]+"):
        d = re.sub(r"^https?://", "", v.lower()).strip("/")
        if not _DOMAIN.match(d):
            return None, f"'{d}' is not a site name like bbc.com."
        if d not in out:
            out.append(d)
    other = "blocked_domains" if key.endswith("allowed_domains") else "allowed_domains"
    if out and ((current or {}).get("web_search") or {}).get(other):
        return None, f"Clear web_search.{other} first: the search takes allowed or blocked sites, not both."
    return out[:20], None


def _place(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = " ".join(str(value or "").split())
    return (s, None) if len(s) <= 60 and all(ord(c) >= 32 for c in s) else (None, f"{key} is too long.")


def _country(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = str(value or "").strip().upper()
    return (s, None) if not s or re.fullmatch(r"[A-Z]{2}", s) else (None, "Country must be a two-letter code like AE.")


SETTINGS = (
    *section(
        "The model",
        S("chat.style", DEFAULT_STYLE, _style, "Who Nova is: her personality, how she feels and how she talks. Rewrite it in your own words."),
        S("chat.light_context", True, values.on_off, "Plain conversation skips the heavy screen context (faster replies)."),
        S("chat.screen_every_s", 30, values.number(0, 3600, int),
          "Seconds since the model last saw the screen before plain conversation gets a picture; 0 only when the words are about the screen."),
        S("web_search.enabled", True, values.on_off, "The provider's own web search."),
        S("web_search.max_uses", 3, values.number(1, 10, int), "Searches per request."),
        S("web_search.allowed_domains", [], _domains, "Only these sites; not together with blocked_domains."),
        S("web_search.blocked_domains", [], _domains, "Never these sites; not together with allowed_domains."),
        # Empty until the location module (novakit/assistant/location.py) fills it from the Mac's location or time
        # zone, or the user says where they are. country stays empty: the API refuses some codes (AE among them,
        # checked 2026-12-16), and a refused tool fails the whole request.
        S("web_search.user_location.city", "", _place, "Where you are, for the search (city level)."),
        S("web_search.user_location.region", "", _place, "The region of that city."),
        S("web_search.user_location.country", "", _country, "A two-letter country code, or empty."),
        S("web_search.user_location.timezone", "", values.matching(r"[A-Za-z_]+/[A-Za-z_+\-]+(?:/[A-Za-z_]+)?",
                                                                  "a time zone like Europe/London"),
          "The time zone, like Europe/London."),
        # On or off per provider (only these have a web search on their side; others use the browser).
        S("web_search.providers.anthropic", True, values.on_off, "Use Anthropic's web search."),
        S("web_search.providers.openrouter", True, values.on_off, "Use OpenRouter's web search."),
        S("web_search.providers.openai", True, values.on_off, "Use OpenAI's web search."),
        S("web_search.providers.gemini", True, values.on_off, "Use Google Search grounding."),
    ),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
# Providers whose API runs a web search on its own side (novakit/brain/providers adapters).
SEARCH_PROVIDERS = tuple(s.key.rsplit(".", 1)[1] for s in SETTINGS if s.key.startswith("web_search.providers."))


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
