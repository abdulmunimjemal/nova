"""Settings for calls (merged into settings.DEFAULTS). Every one is changeable by voice through update_settings.

meetings.enabled   spot calls (another app records and plays sound): called by name or the talk key only, nothing spoken
                   aloud. Nova's microphone is closed whenever another app records, whatever this says
                   (speech.when_mic_in_use)
meetings.assist    "ask" (an offer at each call; nothing is transcribed, kept or sent before the yes), "always",
                   "notes_only" (always, but no help while it runs) or "off"
meetings.auto_help help nobody asked for: "off", "few" (what the user is asked, terms, wrong numbers) or "many"
meetings.length    how long an answer is: short, auto or long
meetings.my_words  the user's own words: "always" kept, "when_unmuted" (when the mute button cannot be read they are kept,
                   and the window says so) or "never"
meetings.notes     write notes after the call
meetings.store     "keep" the transcript, "notes_only", or "nothing". Audio is never kept.
meetings.keep_transcript_days  after this the transcript goes and the notes stay; 0 keeps it
meetings.web_search, .screen, .code_agent   what an answer may use: the web, a picture of the screen, the user's
                   coding agent (which also needs agents.delegate)
meetings.names     tell the others apart by voice and name them, from the call's window, the calendar or the talk
meetings.read_shared_screen    describe in words what the others show on the screen. The picture is never kept.
meetings.hide_when_sharing     Nova's meeting windows are not in what the user shares
meetings.remember  meetings become pages in Nova's memory
meetings.brief     before a meeting in the calendar: what it is about, where it was left and what is open, on a quiet card
meetings.brief_minutes         so long before the start
meetings.look_up   briefs and answers may look in past meetings, Nova's pages and the accounts the user connected (read only)
meetings.about_me  what the model should know about the user in every meeting
meetings.speak     speak replies aloud during a call (off: replies are shown as text)
meetings.apps, .ignore_apps    apps that are always, or never, a call; the rest is judged
meetings.max_cost_usd          for one meeting; 0 is no limit
"""
from __future__ import annotations

import re
from typing import Any

# the list before any app was judged by what it does
OLD_APPS = ("Microsoft Teams, zoom.us, Webex, Slack, FaceTime, Discord, WhatsApp, Skype, Google Chrome, Safari, Arc, "
            "Microsoft Edge, Firefox, Brave Browser")

DEFAULTS: dict[str, Any] = {"meetings": {
    "enabled": True, "assist": "ask", "auto_help": "few", "length": "auto", "my_words": "when_unmuted", "notes": True,
    "store": "keep", "keep_transcript_days": 30, "web_search": True, "screen": True, "read_shared_screen": True,
    "names": True, "code_agent": True, "hide_when_sharing": True, "remember": True, "brief": True, "brief_minutes": 5, "look_up": True, "about_me": "", "speak": False,
    "apps": "", "ignore_apps": "", "max_cost_usd": 1.0}}
RENAMED = {"meetings.cards": "meetings.auto_help"}        # a value the user chose moves to the new name

_CHOICES = {"assist": ("ask", "always", "notes_only", "off"), "auto_help": ("off", "few", "many"),
            "length": ("short", "auto", "long"), "my_words": ("always", "when_unmuted", "never"),
            "store": ("keep", "notes_only", "nothing")}
_NUMBERS = {"brief_minutes": (1, 60, int), "keep_transcript_days": (0, 3650, int), "max_cost_usd": (0, 100, float)}


def owns(key: str) -> bool:
    return key.split(".", 1)[0] == "meetings"


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    leaf = key.split(".", 1)[1]
    s = str(value if value is not None else "").strip()
    if leaf in _CHOICES:
        v, ok = s.lower(), _CHOICES[leaf]
        return (v, None) if v in ok else (None, f"{key} must be one of: {', '.join(ok[:-1])} or {ok[-1]}.")
    if leaf in _NUMBERS:
        lo, hi, kind = _NUMBERS[leaf]
        try:
            n = kind(float(s))
        except ValueError:
            return None, f"{key} must be a number."
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    if leaf in ("apps", "ignore_apps"):
        raw = value if isinstance(value, list) else s.split(",")
        names = [re.sub(r"\.app$", "", str(n).strip(), flags=re.I) for n in raw if str(n).strip()]
        if len(names) > 40 or any(len(n) > 60 or not re.match(r"^[\w .&'+-]+$", n) for n in names):
            return None, f"{key} must be app names separated by commas, like Microsoft Teams, zoom.us."
        return ", ".join(dict.fromkeys(names)), None
    if leaf == "about_me":
        return (s, None) if len(s) <= 2000 else (None, f"{key} is too long (2000 characters at most).")
    v = {"true": True, "yes": True, "on": True, "1": True, "false": False, "no": False, "off": False, "0": False}.get(s.lower())
    return (v, None) if v is not None else (None, f"{key} must be on or off.")


def config(settings) -> dict:
    """The meeting settings from a Settings object or a plain dict, every value checked; a bad one is the default."""
    try:
        s = settings.get() if hasattr(settings, "get") and not isinstance(settings, dict) else (settings or {})
        saved = s.get("meetings") or {}
    except Exception:
        saved = {}
    out = {}
    for leaf, default in DEFAULTS["meetings"].items():
        v, err = validate(f"meetings.{leaf}", saved.get(leaf, default))
        out[leaf] = default if err else v
    for leaf in ("apps", "ignore_apps"):
        out[leaf] = [a.strip().lower() for a in out[leaf].split(",") if a.strip()]
    return out
