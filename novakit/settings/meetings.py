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
from novakit.settings import schema, values
from novakit.settings.schema import S, section

# the list before any app was judged by what it does
OLD_APPS = ("Microsoft Teams, zoom.us, Webex, Slack, FaceTime, Discord, WhatsApp, Skype, Google Chrome, Safari, Arc, "
            "Microsoft Edge, Firefox, Brave Browser")

RENAMED = {"meetings.cards": "meetings.auto_help"}        # a value the user chose moves to the new name


def _apps(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    names = [re.sub(r"\.app$", "", n, flags=re.I) for n in values.items(value, r",")]
    if len(names) > 40 or any(len(n) > 60 or not re.match(r"^[\w .&'+-]+$", n) for n in names):
        return None, f"{key} must be app names separated by commas, like Microsoft Teams, zoom.us."
    return ", ".join(names), None


def _about_me(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = str(value if value is not None else "").strip()
    return (s, None) if len(s) <= 2000 else (None, f"{key} is too long (2000 characters at most).")


SETTINGS = section(
    "Accounts, agents and calls",
    S("meetings.enabled", True, values.on_off,
      "Spot calls (another app records and plays sound): called by name or the talk key only. Nova's microphone is closed whenever another app records."),
    S("meetings.assist", "ask", values.choice("ask", "always", "notes_only", "off"),
      "ask: an offer at each call, nothing transcribed before the yes; always; notes_only: always, but no help while it runs; off."),
    S("meetings.auto_help", "few", values.choice("off", "few", "many"),
      "Help nobody asked for: off, few (what you are asked, terms, wrong numbers) or many."),
    S("meetings.length", "auto", values.choice("short", "auto", "long"), "How long an answer is."),
    S("meetings.my_words", "when_unmuted", values.choice("always", "when_unmuted", "never"),
      "Your own words: always kept, kept when unmuted (when the mute button cannot be read they are kept), or never."),
    S("meetings.notes", True, values.on_off, "Write notes after the call."),
    S("meetings.store", "keep", values.choice("keep", "notes_only", "nothing"),
      "keep the transcript, keep notes_only, or keep nothing. Audio is never kept."),
    S("meetings.keep_transcript_days", 30, values.number(0, 3650, int), "After this many days the transcript goes and the notes stay; 0 keeps it."),
    S("meetings.web_search", True, values.on_off, "An answer may use the web."),
    S("meetings.screen", True, values.on_off, "An answer may use a picture of the screen."),
    S("meetings.read_shared_screen", True, values.on_off, "Describe in words what the others show on the screen (the picture is never kept)."),
    S("meetings.names", True, values.on_off, "Tell the others apart by voice and name them, from the call's window, the calendar or the talk."),
    S("meetings.code_agent", True, values.on_off, "An answer may use your coding agent (also needs agents.delegate)."),
    S("meetings.hide_when_sharing", True, values.on_off, "Nova's meeting windows are not in what you share."),
    S("meetings.remember", True, values.on_off, "Meetings become pages in Nova's memory."),
    S("meetings.brief", True, values.on_off, "Before a meeting in the calendar: what it is about, where it was left and what is open."),
    S("meetings.brief_minutes", 5, values.number(1, 60, int), "The brief comes this many minutes before the start."),
    S("meetings.look_up", True, values.on_off,
      "Briefs and answers may look in past meetings, Nova's pages and the accounts you connected (read only)."),
    S("meetings.about_me", "", _about_me, "What the model should know about you in every meeting."),
    S("meetings.speak", False, values.on_off, "Speak replies aloud during a call (off: shown as text)."),
    S("meetings.apps", "", _apps, "Apps that are always a call, separated by commas; the rest is judged."),
    S("meetings.ignore_apps", "", _apps, "Apps that are never a call, separated by commas."),
    S("meetings.max_cost_usd", 1.0, values.number(0, 100), "The most one meeting may cost, in US dollars; 0 is no limit."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)


def config(settings) -> dict:
    """The meeting settings from a Settings object or a plain dict, every value checked; a bad one is the default."""
    saved = values.read(settings).get("meetings") or {}
    out = {}
    for leaf, default in DEFAULTS["meetings"].items():
        v, err = validate(f"meetings.{leaf}", saved.get(leaf, default))
        out[leaf] = default if err else v
    for leaf in ("apps", "ignore_apps"):
        out[leaf] = [a.strip().lower() for a in out[leaf].split(",") if a.strip()]
    return out
