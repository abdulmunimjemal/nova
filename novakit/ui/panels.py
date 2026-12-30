"""Logic behind the menu bar box, the Settings panel and the first run, kept free of AppKit so it is tested.

- Command box placement (Freefall CommandBox.swift): the popover under the menu bar icon only when the icon is
  drawn, visible, on its screen and clear of the camera notch; otherwise a floating box under the menu bar.
- Settings panel schema: the settings of novakit/settings that have a plain name (LABELS), grouped, each with a control made
  from its type, read fresh each time.
- First run (Freefall Onboarding.swift): Agent, What is sent, Permissions, Voice, then an optional Practice.
  The consent page and the permissions page are gates that Skip never passes.
"""
from __future__ import annotations

import re

from novakit import settings as settings_mod
from novakit.settings import _flatten
from novakit.settings import avatar, chat
from novakit.settings.drawing import COLOURS, mascot_look
from novakit.ui.overlay.drawkit import intersects
from novakit.voice.listen import hotkeys

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ------------------------------------------------------------------------------- command box placement
def notch(left_area, right_area):
    """The notch rect (x, y, w, h) between NSScreen.auxiliaryTopLeftArea and auxiliaryTopRightArea, or None."""
    if not left_area or not right_area:
        return None
    lx, ly, lw, lh = left_area
    rx, ry, rw, rh = right_area
    if lw <= 0 or lh <= 0 or rw <= 0 or rh <= 0 or rx <= lx + lw:
        return None
    return (lx + lw, min(ly, ry), rx - (lx + lw), max(lh, rh))


def presentation(button, visible: bool, screen, notch_rect) -> str:
    """'popover' when the icon's button is drawn, visible, on its screen and clear of the notch; else 'floating'."""
    if not visible or not button or not screen:
        return "floating"
    bx, by, bw, bh = button
    if bw <= 0 or bh <= 0:
        return "floating"
    sx, sy, sw, sh = screen
    mx, my = bx + bw / 2, by + bh / 2
    if not (sx <= mx < sx + sw and sy <= my < sy + sh):
        return "floating"
    if notch_rect and intersects(notch_rect, button):
        return "floating"
    return "popover"


def floating_origin(size, visible_frame, gap: float = 12):
    """Bottom-left origin of the floating box: centred, just under the menu bar (AppKit coordinates)."""
    w, h = size
    vx, vy, vw, vh = visible_frame
    return (round(vx + vw / 2 - w / 2), round(vy + vh - h - gap))


# ------------------------------------------------------------------------------------ settings panel
GROUPS = [
    ("profile", "About you", "What Nova calls you."),
    ("look", "Nova's look", "How Nova looks on your screen, and how to refer to Nova."),
    ("speed", "Speed and pacing", "How fast Nova acts and how long it waits for apps."),
    ("safety", "Safety and confirmations", "When Nova asks before acting."),
    ("modes", "Modes", "How Nova acts: on screen, in the background, dry run or guide."),
    ("model", "Provider and model", "Which model Nova thinks with."),
    ("voice", "Voice and microphone", "How Nova listens and talks."),
    ("hotkeys", "Hotkeys", "Keyboard shortcuts."),
    ("meetings", "Meetings", "Briefs, help and notes for your calls."),
    ("pointer", "Pointer and drawings", "Nova's own cursor, how close a click must be, and drawings on screen."),
    ("schedule", "Brief, checks and quiet hours", "When Nova looks at your accounts and speaks up."),
    ("accounts", "Accounts", "Which accounts Nova reads."),
    ("history", "History", "What Nova keeps about the tasks it ran."),
    ("updates", "Updates", "Signed updates from your own feed."),
    ("reports", "Anonymous reports", "What breaks, so it can be fixed."),
    ("advanced", "Advanced", "Everything else."),
]
GROUP_RULES = [   # first match wins, on the dotted key
    # Setup keeps the main path simple: live providers, custom base URLs, speech engines, the other
    # agents and setup's own switches are all here, under Advanced.
    ("advanced", r"^live\.|base_url|^speech\.(engine|server_url)$|^setup\.|^agents\.|^downloads\.|^decider\."),
    ("meetings", r"^meetings\."),
    ("look", r"^mascot\.|^persona\."),
    ("profile", r"^user\."),
    ("updates", r"^updates\."),
    ("reports", r"^telemetry\."),
    ("history", r"^history\."),
    ("accounts", r"^accounts\."),
    ("schedule", r"^brief\.|^checks\.|^quiet_hours|^urgent_|^speak_policy|^proactive"),
    ("hotkeys", r"hotkey|shortcut"),
    ("voice", r"^listening\."),
    ("modes", r"(^|\.)mode(s)?(\.|$)|dry_run|background_input|guide"),
    ("safety", r"safety|confirm|approv|risk|sensitive|stroke|strict"),
    ("pointer", r"pointer|tolerance|cursor|companion|buddy|draw|overlay"),
    ("voice", r"voice|speech|tts|stt|microphone|(^|\.)mic|listen|wake|hearing|stay_awake|silence|language"),
    ("model", r"model|provider|brain|effort|base_url|endpoint|compact"),
    ("speed", r"speed|pacing|pace|settle|wait|delay|timeout|fast|careful"),
]
# What the window shows: a setting with a plain name here. Every other one (tuning, addresses, what only one provider has)
# is changed by asking Nova, or in settings.json (docs/configuration.md).
LABELS = {
    "speech.language": ("Language you speak", "Like en, ar or fr. auto: Nova finds out."),
    "speech.microphone": ("Microphone", ""),
    "speech.when_mic_in_use": ("When another app uses the microphone", "close: Nova lets go of it until that app is done. listen: "
                               "Nova keeps listening beside it."),
    "speech.voice_id": ("When someone else speaks", "hint: Nova knows it is not you, and decides. gate: Nova ignores them. Needs "
                        "your voice: run setup again, or say: learn my voice."),
    "voice.replies": ("Speak answers out loud", "Off: answers are only written in the window."),
    "voice.name": ("Voice", ""),
    "voice.rate": ("Speaking speed", "0.7 is slow, 1 is normal, 1.4 is fast."),
    "safety.level": ("How careful", "relaxed: what you asked for just runs. careful: every risky step asks first. off: nothing asks."),
    "hands.input_mode": ("How Nova works on your Mac", "drive: with the mouse and keyboard, as you would. background: without taking "
                         "the mouse where it can. guide: shows you where to click. dry_run: only says what it would do."),
    "drawing.enabled": ("Draw on the screen", "Circles and arrows, to show you something."),
    "persona.pronouns": ("Pronouns", "Auto goes with the voice: {subject} and {object} now."),
    "mascot.style": ("Style", "The mascot, or an avatar of a person that you dress."),
    "mascot.colour": ("Colour", "Pick one, or choose your own."),
    "mascot.avatar_follows_voice": ("Avatar matches the voice", "Turns off when you pick a part yourself."),
    "mascot.tip": ("Antenna tip", ""),
    "mascot.cheeks": ("Pink cheeks", ""),
    "mascot.feelings": ("Feelings on its face", "The face shows a feeling that fits what Nova says."),
    **{avatar.PREFIX + name: (slot["name"], "") for name, slot in avatar.SLOTS.items()},
    "companion.follow_cursor": ("Mascot follows the pointer", ""),
    "companion.bubbles": ("Show words beside the mascot", ""),
    "catch_up.enabled": ("Catch up after sleep", "Tells you once what came due while the Mac was asleep."),
    "agents.delegate": ("Hand big jobs to a coding agent", "Claude Code or Codex, when one is signed in on this Mac."),
    "agents.delegate_prefer": ("Which one first", ""),
    "agents.delegate_can_edit": ("It may change files", ""),
    "agents.hermes.mode": ("Learn from Hermes", "keep_updated: Nova reads what Hermes knows about you, read-only, and "
                           "keeps it updated. separate: turn it off."),
    "agents.openclaw.mode": ("Learn from OpenClaw", "keep_updated: read-only and kept updated. separate: turn it off."),
    "setup.speak_problems": ("Say key problems out loud", ""),
    "setup.sounds": ("Sounds in setup", ""),
    "telemetry.enabled": ("Send anonymous reports", "What failed and how long it took. Never your words, your screen or "
                          "any name."),
    "router.enabled": ("Pick the model by the request", "A decision model judges how hard each request is. Off: the "
                       "usual model does everything."),
    "smart_model.model": ("Smart model", "The stronger model for hard requests and for tasks that get stuck."),
    "decider.steps": ("Simple things at once", "live: a request that is one simple step, like opening an app, scrolling or a "
                      "menu command, is done on this Mac with no cloud call. off: the bigger model does it all."),
    "decider.learn": ("Learn what to hand over", "When a simple step was not what you wanted, the bigger model gets it next "
                      "time; what goes well is done on this Mac sooner. Off: the same limit for every step."),
    "safety.block_remote_scripts": ("Block downloaded scripts", "On: Nova never runs a script fetched from the network "
                                    "or a file macOS marked as downloaded, in any safety level. Only you can turn it off here."),
    "safety.remember_yes": ("Remember my yes", "A routine step you said yes to once runs next time without asking. "
                            "Say: ask me again before you submit that."),
    "user.name": ("Your name", "What Nova calls you. You can also say: call me Sam."),
    "chat.style": ("Personality", "Who Nova is, how {subject} {feels} and {talks}. Say it in your own words."),
    "web_search.enabled": ("Web search", "The model looks up current facts (news, weather, prices) and answers "
                           "by voice, without opening the browser."),
    "speech.act_early": ("Begin before I finish", "work: do each part of my request as I say it; what cannot be undone, "
                         "like sending, waits until I finish. stop: only an order to stop. "
                         "off: wait for the end."),
    "speech.turn": ("Know when I am done", "model: a small model on this Mac hears whether the sentence is finished, so "
                    "Nova answers sooner and waits while you think. silence: always the same silence."),
    "speech.end_silence_ms": ("End of speech after", "Milliseconds of silence. Below 500, words after a short "
                              "pause get cut off."),
    "stay_awake_min": ("Stay awake for", "Minutes Nova keeps listening after the last reply."),
    "brief.enabled": ("Morning brief", ""),
    "brief.time": ("Brief time", ""),
    "brief.rule": ("When the brief comes", ""),
    "quiet_hours": ("Quiet hours", "No proactive speech or notifications in this window."),
    "urgent_breaks_quiet_hours": ("Urgent alerts in quiet hours", ""),
    "checks.enabled": ("Background checks", ""),
    "checks.busy_days": ("Busy days", ""),
    "checks.busy_start": ("Busy hours start", ""),
    "checks.busy_end": ("Busy hours end", ""),
    "checks.busy_every_min": ("Check every (busy hours)", "Minutes."),
    "checks.other_every_min": ("Check every (other times)", "Minutes."),
    "checks.services": ("Look in your connected services", "Reads what is new in the services you connected in other "
                        "programs. Read only. Those that only Claude Code has use your Claude plan."),
    "speech.decide": ("Without \"Hey Nova\", while asleep", "wake: ignored, and it stays on this Mac. model: what is said near the Mac "
                      "goes to your model provider as text, to tell whether it was for Nova."),
    "checks.services_every_min": ("Look in them every", "Minutes."),
    "checks.services_skip": ("Services to leave alone", "Names separated by commas."),
    "speak_policy": ("When to speak up", ""),
    "learning.reflect_after_sessions": ("Learn after each conversation", "Updates memory and skills."),
    "history.enabled": ("Keep task history", "Each task with its timing, for the History view."),
    "history.keep_tasks": ("Tasks kept", "The newest tasks kept in History."),
    "history.keep_typed_text": ("Keep typed text in history", "Off: a step that typed shows only how many "
                                "characters it typed."),
    "updates.check_daily": ("Check for updates daily", "Reads your update feed once a day; installs only when "
                            "you choose."),
    "listening.mode": ("Listening", "passive: only when you call Nova (the wake word, or speech the quick check "
                       "says is for Nova). active: everything you say is for Nova. Tap the talk key, or say \"listen "
                       "to everything\" or \"only when I call you\"."),
    "listening.active_idle_min": ("Back to passive after", "Minutes with nothing heard before listening to everything "
                                  "turns itself off. 0: never."),
    "hotkeys.talk": ("Talk key", "Tap it to switch between listening to everything and only when you call Nova; hold "
                     "it to talk. Right Option by default. For fn, say: make my talk key fn."),
    "hotkeys.tap_ms": ("Tap or hold", "Milliseconds: a press of the talk key shorter than this is a tap."),
    "hotkeys.open": ("Open the command box", ""),
    "hotkeys.stop": ("Stop key", "An extra stop key. Esc twice always stops."),
    "hotkeys.meeting_say": ("What do I say", "In a meeting: words you can say now."),
    "hotkeys.meeting_catch_up": ("Catch me up", "In a meeting: what you missed."),
    "hotkeys.meeting_panel": ("Show the meeting window", "In a meeting: shows or hides it."),
    "meetings.enabled": ("Notice calls", "Nova goes quiet while another app is in a call."),
    "meetings.assist": ("Help in calls", "ask: an offer at each call, and nothing happens before your yes. always: without "
                        "asking. notes_only: only notes, no help while the call runs. off."),
    "meetings.auto_help": ("Help nobody asked for", "few: when you are asked something, a term, a wrong number. many: more. "
                           "off: only when you press."),
    "meetings.length": ("Length of answers", ""),
    "meetings.my_words": ("Keep my words", "when_unmuted: not what you say while muted in the call. When Nova cannot see "
                          "the mute button it keeps them, and says so."),
    "meetings.notes": ("Write notes after a call", ""),
    "meetings.store": ("What is kept", "keep: transcript and notes. notes_only. nothing: gone when the call ends. Sound is "
                       "never kept."),
    "meetings.keep_transcript_days": ("Keep transcripts for", "Days. After that the notes stay. 0: for ever."),
    "meetings.web_search": ("Answers may search the web", ""),
    "meetings.screen": ("Answers may look at my screen", "Only when you ask about the screen."),
    "meetings.names": ("Name the speakers", "The others are told apart by voice and named when the call window, your calendar or "
                       "the talk shows who they are. Their voices are not kept."),
    "meetings.read_shared_screen": ("Read shared screens", "What others show is described in words for answers and notes. The "
                                    "picture is not kept."),
    "meetings.code_agent": ("Answers may ask my coding agent", "Read only."),
    "meetings.hide_when_sharing": ("Hide when I share my screen", "The meeting windows are not in what others see."),
    "meetings.remember": ("Remember meetings", "Meetings become pages in Nova's memory."),
    "meetings.brief": ("Brief before a meeting", "From your calendar: what it is about, where it was left and what is open. On a "
                       "quiet card."),
    "meetings.brief_minutes": ("Show the brief", "Minutes before the start."),
    "meetings.look_up": ("Look in my notes and accounts", "For briefs and answers: past meetings, Nova's pages, and the mail, files "
                         "and messages you connected. Read only."),
    "meetings.about_me": ("About me in meetings", "What the model should know, for example your role."),
    "meetings.speak": ("Speak during a call", ""),
    "meetings.apps": ("Always a call", "Apps, separated by commas."),
    "meetings.ignore_apps": ("Never a call", "Apps, separated by commas."),
    "meetings.max_cost_usd": ("Most a meeting may cost", "Dollars. 0: no limit."),
}
RANGES = {    # (min, max, step) of a number's control; novakit/settings accepts all of each range
    "stay_awake_min": (0.25, 30, 0.25),
    "listening.active_idle_min": (0, 240, 1),
    "hotkeys.tap_ms": (150, 1000, 10),
    "meetings.keep_transcript_days": (0, 3650, 1),
    "meetings.max_cost_usd": (0, 100, 0.25),
    "meetings.brief_minutes": (1, 60, 1),
    "history.keep_tasks": (10, 2000, 10),
    "checks.busy_every_min": (5, 1440, 5),
    "checks.other_every_min": (5, 1440, 5),
    "checks.services_every_min": (5, 1440, 5),
}


def group_of(key: str) -> str:
    low = key.lower()
    for g, rx in GROUP_RULES:
        if re.search(rx, low):
            return g
    return "advanced"


SHORTCUT_KEYS = tuple(f"hotkeys.{slot}" for slot in hotkeys.SLOTS)


def swatches() -> list[dict]:
    """The mascot's named colours, for the pickers in setup and Settings."""
    return [{"id": name, "name": name.capitalize(), "hex": hex_} for name, hex_ in COLOURS.items()]


# A setting that means something only while another has a value.
SHOWN_IF = {**{key: ("mascot.style", "mascot") for key in ("mascot.colour", "mascot.tip", "mascot.cheeks")},
            **{key: ("mascot.style", "avatar") for key in (avatar.FOLLOWS, *(avatar.PREFIX + n for n in avatar.SLOTS))}}


def kind_of(key: str, default, choices) -> str:
    if key == "mascot.colour":
        return "colour"                  # swatches, and a picker for any other colour
    if key.startswith(avatar.PREFIX) and "palette" in avatar.SLOTS[key.removeprefix(avatar.PREFIX)]:
        return "swatches"                # these colours only
    if key in SHORTCUT_KEYS:
        return "shortcut"                # a recorder in the window: press the key, or a modifier on its own
    if choices:
        return "select"
    if "microphone" in key.lower() or key.lower().endswith(".mic"):
        return "microphone"
    if isinstance(default, bool):
        return "switch"
    if isinstance(default, (int, float)):
        return "slider" if key.lower().endswith("speed") or key.lower() == "speed" else "number"
    if isinstance(default, list):
        if len(default) == 2 and all(isinstance(x, str) and TIME_RE.match(x) for x in default):
            return "timerange"
        return "list"
    if isinstance(default, str) and TIME_RE.match(default):
        return "time"
    if isinstance(default, str) and len(default) > 60:
        return "textarea"
    return "text"


_TOKEN = re.compile(r"^[a-z0-9][a-z0-9_.+:-]*$")


def probe_choices(key: str, default) -> list | None:
    """The allowed values of a text setting, read from its own validation message ("must be one of: a, b or c"),
    so pickers follow novakit/settings as it grows. None when the setting is free text."""
    if not isinstance(default, str):
        return None
    try:
        _clean, err = settings_mod._validate(key, "zzq-not-a-choice")
    except Exception:
        return None
    m = re.search(r"must be (?:one of:? )?(.+?)\.?$", str(err or ""))
    if not m:
        return None
    items = [x.strip() for x in re.split(r",\s*|\s+or\s+", m.group(1)) if x.strip()]
    items = ["" if x == "empty" else x for x in items]
    if not 2 <= len(items) <= 24 or not all(x == "" or _TOKEN.match(x) for x in items) or \
            any(re.match(r"^[a-z]\d$", x) for x in items):    # "x0,y0,x1,y1 or empty" is a format, not choices
        return None
    if default not in items:
        return None
    return items


def prefs_schema(values: dict) -> dict:
    """The settings with a plain name, as {key, group, label, help, kind, value, default, choices, min, max, step}, grouped,
    with the look as it is now."""
    flat_values = _flatten(values)
    worn = avatar.chosen(values.get("mascot") or {}, (values.get("voice") or {}).get("name"))
    flat_values.update({avatar.PREFIX + name: pick for name, pick in worn.items()})     # as the avatar is drawn
    flat_values["chat.style"] = chat.personality(values)                   # a default one in the words that fit now
    words = chat.words(chat.pronouns(values))
    by_group: dict[str, list] = {}
    for key, default in _flatten(settings_mod.DEFAULTS).items():
        if key not in LABELS:
            continue
        choices = probe_choices(key, default)
        label, help_ = LABELS[key]
        help_ = help_.format_map(words)
        item = {"key": key, "group": group_of(key), "label": label, "help": help_,
                "kind": kind_of(key, default, choices), "value": flat_values.get(key, default),
                "default": default, "choices": list(choices) if choices else None}
        if item["kind"] == "colour":
            item["swatches"] = swatches()
        if key == "persona.pronouns":
            item["names"] = [c.capitalize() for c in item["choices"]]
        if key.startswith(avatar.PREFIX):
            picks = avatar.options(key.removeprefix(avatar.PREFIX))
            item["names"] = [picks[c]["name"] for c in item["choices"]]
            if item["kind"] == "swatches":
                item["swatches"] = [{"id": i, "name": p["name"], "hex": p["hex"]} for i, p in picks.items()]
        if key in SHOWN_IF:
            item["show_if"] = dict(zip(("key", "value"), SHOWN_IF[key]))
        if key in RANGES:
            item["min"], item["max"], item["step"] = RANGES[key]
        elif item["kind"] == "slider":
            item["min"], item["max"], item["step"] = 0, 1, 0.5
        by_group.setdefault(item["group"], []).append(item)
    groups = [{"id": g, "title": t, "about": a, "items": by_group[g]} for g, t, a in GROUPS if by_group.get(g)]
    # The look as the app draws it, and a random avatar, so the window can show one and offer the other.
    return {"groups": groups, "look": mascot_look(values), "surprise": avatar.surprise()}
