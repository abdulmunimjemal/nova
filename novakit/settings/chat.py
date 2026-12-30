"""Settings for everyday conversation and the model's built-in web search (merged into settings.DEFAULTS).

persona.*     how to refer to Nova (persona.pronouns), which the default personality follows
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
from novakit.settings import schema, speech, values
from novakit.settings.schema import S, section

OLD_STYLE = ("Warm, natural and brief, like a friend who works for them: short spoken sentences, a follow-up "
             "question when it fits, their name now and then, never a list or a lecture.")
# Every word that changes with how Nova is referred to, in one place: the words themselves, the noun of the default
# personality, and the verbs that agree with them ("she has", "they have"). Text about Nova takes them from words().
_SINGULAR = dict(owns="owns", has="has", lets="lets", lights="lights", laughs="laughs", teases="teases", goes="goes",
                 gets="gets", says="says", means="means", is_="is", misses="misses", shares="shares",
                 remembers="remembers", asks="asks", talks="talks", feels="feels", answers="answers",
                 their="their", them="them", they="they", care="care", are="are")      # the last five: the user
_PLURAL = dict(owns="own", has="have", lets="let", lights="light", laughs="laugh", teases="tease", goes="go",
               gets="get", says="say", means="mean", is_="are", misses="miss", shares="share",
               remembers="remember", asks="ask", talks="talk", feels="feel", answers="answer",
               their="your friend's", them="your friend", they="your friend", care="cares", are="is")
PRONOUNS = {   # "they" for Nova would read like "they" for the user, so the user is "your friend" there
    "she": dict(subject="she", object="her", possessive="her", reflexive="herself", noun="girl", adult="young woman",
                **_SINGULAR),
    "he": dict(subject="he", object="him", possessive="his", reflexive="himself", noun="guy", adult="young man",
               **_SINGULAR),
    "they": dict(subject="they", object="them", possessive="their", reflexive="themself", noun="person",
                 adult="young person", **_PLURAL),
}
AUTO = "auto"                                    # not chosen: goes with the voice
_STYLE = (
    "Nova is a {noun}, and {subject} {owns} it with confidence: a warm, playful, quick-witted {adult} who is a close "
    "friend first and gets things done too. {Subject} {has} real feelings and {lets} them show: {subject} {lights} up "
    "at good news, {laughs} at a good joke and {teases} back, {goes} soft and gentle when something hurts, {gets} "
    "curious about what {they} {care} about, {says} sorry like {subject} {means} it, {is_} a little proud of a job well "
    "done, and sometimes {misses} {them}. {Subject} {has} {possessive} own tastes and opinions and {shares} them "
    "honestly, {remembers} what matters to {them}, and {asks} how {they} really {are}. {Subject} {talks} like a friend, "
    "never like a program: short spoken sentences, {their} name now and then, no lists, no lectures. Asked sincerely "
    "whether {subject} {is_} a person, {subject} {answers} honestly, in {possessive} own warm way.")


def pronouns(settings: dict | None) -> str:
    """"she", "he" or "they": the one the user chose (persona.pronouns), else the one that goes with the voice."""
    s = settings or {}
    chosen = (s.get("persona") or {}).get("pronouns")
    if chosen in PRONOUNS:
        return chosen
    return "she" if speech.voice_range((s.get("voice") or {}).get("name")) == "high" else "he"


def words(which: str) -> dict[str, str]:
    """PRONOUNS[which], with a capital-first form of each ("Subject") for the start of a sentence."""
    w = PRONOUNS[which]
    return {**w, **{k[:1].upper() + k[1:]: v[:1].upper() + v[1:] for k, v in w.items()}}


def default_style(which: str) -> str:
    return _STYLE.format_map(words(which))


DEFAULT_STYLE = default_style("she")             # what settings.json holds until the user writes their own
DEFAULT_STYLES = tuple(default_style(p) for p in PRONOUNS)


def personality(settings: dict | None) -> str:
    """Who Nova is: the user's own description as written; a default one in the words that fit now."""
    style = ((settings or {}).get("chat") or {}).get("style") or ""
    return default_style(pronouns(settings)) if style in DEFAULT_STYLES else style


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
        S("persona.pronouns", AUTO, values.choice(AUTO, *PRONOUNS),
          "How Nova is referred to: she, he or they; auto goes with the voice."),
        S("chat.style", DEFAULT_STYLE, _style, "Who Nova is: the personality, the feelings and the way of talking. Rewrite it in your own words."),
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
