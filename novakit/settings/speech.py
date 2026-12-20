"""Settings for hearing, speaking and keyboard shortcuts (merged into settings.DEFAULTS).

speech.*   how Nova hears: language hint, engine, microphone, partial transcripts, end of speech over a hum
voice.*    how Nova speaks: replies on or off, which voice, how fast
hotkeys.*  the talk key (tap: listening mode, hold: talk), open the Nova window, stop, Return / Esc to answer
           a pending yes
listening.*  passive (the wake word, plus the quick "is it for me?" check) or active (everything heard is
           for Nova), and when active goes back to passive by itself

All of them can be changed by voice through update_settings ("speak a bit faster", "use the Moon
microphone", "make my talk key right command", "listen to everything").
"""
from __future__ import annotations

import re
from typing import Any
from novakit.settings.values import on_off
from novakit.voice.listen import engines
from novakit.voice.listen import hotkeys
from novakit.voice.speak import pocket

DEFAULTS: dict[str, Any] = {
    "speech": {
        "language": "en",            # the language the user speaks: a hint for the engine ("auto" = detect)
        "engine": "auto",            # auto, fluid-pro, parakeet-v2, parakeet-v3, canary-180m, whisper-small,
                                     # whisper-turbo, whisper-local, openai
        "clean_mode": True,          # fluid-pro: drop fillers ("um") and repeated words (measured: fewer errors)
        "server_url": "",            # the whisper-local server (loopback only); "" = http://127.0.0.1:8178/v1
        "microphone": "",            # device name or UID; "" = the system default (unplugged: the default)
        # Another app records (a call, a dictation): close Nova's microphone, the talk key opens it while it is held |
        # listen: beside that app, without call processing, so "Hey Nova" works then too.
        "when_mic_in_use": "close",
        "partials": True,            # transcribe while the user talks (captions, acting early)
        # What may run before the user finishes the sentence: off | stop (only an order to stop) | work (also each part of the request as it is said, when the local model hears that it is
        # complete; what cannot be undone waits for the end. novakit/app/ahead.py; since 19 Dec 2026).
        "act_early": "work",
        "end_on_hum_ms": 750,        # a steady hum this long after speech ends the utterance (0 = off)
        # Freefall audio/vad.py hangover_ms 500: shorter cut off words said after a short pause (measured).
        # early_pause_ms (Freefall audio/early.py 250): transcription starts in the pause, so it is ready at the end.
        "end_silence_ms": 500,       # silence that ends what the user says
        "early_pause_ms": 190,       # quiet that starts the early transcript (before the end) and the turn check
        # model: the local model hears whether the sentence is finished and shortens or lengthens that silence
        # (novakit/brain/decide/turn.py); silence: always end_silence_ms
        "turn": "model",
        # Asleep, speech without the wake word (novakit/brain/decide/heard_gate.py). wake: ignored, it stays on this Mac.
        # model: its text goes to the model provider, which says whether it was for Nova.
        "decide": "wake",
        "decide_awake": "parallel",  # awake, no name: parallel (brain starts, words held until the verdict) | first
        "decide_threshold": 0.5,     # probability at or above which the words are for Nova (awake)
        "decide_threshold_asleep": 0.65,  # asleep: a wrong yes talks over the room, so a higher bar
        "decide_min_words": 2,       # shorter utterances are not sent (cost guard)
        "decide_max_per_min": 20,    # at most this many decisions a minute (a busy room); the rest: wake word rule
        "decide_timeout_s": 2.5,     # no verdict in time: the wake word rule for that utterance
        "voice_id": "hint",          # hint: voice ID is context for the decision | gate: other voices are dropped
    },
    "voice": {
        "replies": True,             # speak replies out loud (off: written in the Nova window only)
        "name": "alba",              # alba (a woman's voice) | javert (a man's)
        "rate": 1.0,                 # speaking speed, 0.7 to 1.4
        "output": "auto",            # auto (clean on headphones, echo-cancelled on speakers) | clean | call
        # Which voice speaks (novakit/voice/speak/cloud.py). local: this Mac (the default: a local voice).
        # auto: the cloud voice whose key exists (OpenRouter, then OpenAI), else this Mac. openrouter | openai:
        # that cloud voice. Any cloud failure falls back to this Mac's voice for that sentence.
        "engine": "local",           # local | auto | openrouter | openai
        "cloud_model": "",           # "" = the engine default (OpenRouter: elevenlabs/eleven-turbo-v2.5)
        "cloud_voice": "",           # "" = the engine's default voice
        "cloud_timeout_s": 3.0,      # no audio this soon: this sentence in this Mac's voice
        "cloud_retry_s": 60,         # after a failure, this Mac's voice for this long before trying again
        "cloud_rate": 0,             # sample rate of the cloud audio; 0 = from the reply (else 24000)
    },
    "hotkeys": {
        "enabled": True,
        # The talk key. A modifier on its own (rightoption, rightcmd, rightcontrol, fn): a tap switches between
        # listening to everything and only when called, a hold is push to talk. A combination
        # (control+shift+space): hold to talk.
        "talk": "rightoption",
        "tap_ms": 350,               # a press of the talk key shorter than this is a tap, longer is a hold
        "open": "shift+cmd+space",   # opens the Nova window ("" = none)
        "stop": "",                  # an extra stop key ("" = none; Esc twice always stops)
        "meeting_say": "control+option+cmd+w",        # in a meeting: what do I say
        "meeting_catch_up": "control+option+cmd+u",   # what did I miss
        "meeting_panel": "control+option+cmd+m",      # show or hide the meeting window
        "keyboard_confirm": True,    # Return = yes, Esc = no while Nova waits for a spoken yes
        "talk_moved": False,         # set once the input-source clash was handled on this Mac
        "talk_key_updated": False,   # set once an old default talk key moved to Right Option (a picked key stays)
    },
    # How Nova listens (novakit/voice/listen/listen_mode.py). passive: the wake word, plus the quick "is it for me?"
    # decision (speech.decide). active: everything heard is for Nova, no wake word and no decision call; the stop,
    # cancel and pause words work as always. Active goes back to passive after active_idle_min minutes with
    # nothing heard (0 = never) and when the user ends the conversation ("that's all", "go to sleep").
    "listening": {
        "mode": "passive",
        "active_idle_min": 10,
    },
}
LISTEN_MODES = ("passive", "active")
_LISTEN_ALIASES = {"everything": "active", "all": "active", "always": "active", "on": "active",
                   "listen to everything": "active", "open": "active", "conversation": "active",
                   "wake": "passive", "wake word": "passive", "wake-word": "passive", "off": "passive",
                   "normal": "passive", "only when called": "passive", "when called": "passive"}
VOICES = pocket.VOICES
VOICE_ENGINES = ("auto", "openrouter", "openai", "local")
_CHOICES = {"speech.when_mic_in_use": ("close", "listen"), "speech.decide": ("model", "wake"), "speech.decide_awake": ("parallel", "first"),
            "speech.voice_id": ("hint", "gate"), "speech.turn": ("model", "silence"), "voice.engine": VOICE_ENGINES}
_NUMBERS = {"speech.decide_threshold": (0.05, 0.95, float), "speech.decide_threshold_asleep": (0.05, 0.95, float),
            "speech.decide_min_words": (0, 20, int),
            "speech.decide_max_per_min": (0, 120, int), "speech.decide_timeout_s": (0.5, 10.0, float),
            "voice.cloud_timeout_s": (1.0, 20.0, float), "voice.cloud_retry_s": (0, 3600, int),
            "voice.cloud_rate": (0, 96000, int), "hotkeys.tap_ms": (150, 1000, int),
            "listening.active_idle_min": (0, 240, float)}
_ID = re.compile(r"^[A-Za-z0-9._:/@+\-]{0,120}$")
ACT_EARLY = ("off", "stop", "work")
RATE_MIN, RATE_MAX = 0.7, 1.4


def owns(key: str) -> bool:
    return key.split(".", 1)[0] in DEFAULTS


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """(clean value, error) for a speech.*, voice.* or hotkeys.* key. `current`: all settings (for the
    shortcut conflict rules, which compare against the other shortcuts)."""
    group, leaf = key.split(".", 1)
    default = DEFAULTS[group][leaf]
    if isinstance(default, bool):
        return on_off(key, value)
    if key == "listening.mode":
        t = " ".join(str(value if value is not None else "").strip().lower().replace("_", " ").split())
        t = t.removesuffix(" mode").removesuffix(" listening").strip()
        t = _LISTEN_ALIASES.get(t, t)
        return (t, None) if t in LISTEN_MODES else (None, "listening.mode must be passive or active.")
    if key in _CHOICES:
        s = str(value).strip().lower().replace(" ", "-")
        s = {"mac": "local", "this-mac": "local", "caramel": "local", "pocket": "local", "pocket-tts": "local",
             "cloud": "auto",
             "on": "model" if key == "speech.decide" else s, "off": "wake" if key == "speech.decide" else s}.get(s, s)
        ok = _CHOICES[key]
        return (s, None) if s in ok else (None, f"{key} must be one of {', '.join(ok)}.")
    if key in _NUMBERS:
        lo, hi, kind = _NUMBERS[key]
        try:
            raw = str(value).strip().lower()
            if key == "listening.active_idle_min" and raw in ("never", "off", "none"):
                raw = "0"
            raw = raw.removesuffix("ms").removesuffix("minutes").removesuffix("min").strip()
            n = kind(float(raw.rstrip("s%").strip()))
        except (TypeError, ValueError):
            return None, f"{key} must be a number."
        if key == "listening.active_idle_min" and n == int(n):
            n = int(n)
        if key == "voice.cloud_rate" and n and n < 8000:
            return None, "voice.cloud_rate must be 0 (from the reply) or a sample rate like 24000."
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi}.")
    if key in ("voice.cloud_model", "voice.cloud_voice"):
        s = str(value or "").strip()
        if s.lower() in ("default", "none", "auto"):
            s = ""
        return (s, None) if _ID.match(s) else (None, f"{key} must be a model or voice id like elevenlabs/eleven-flash-v2.5.")
    if key == "speech.language":
        try:
            return (engines.normalize_language(value) or "auto"), None
        except ValueError as e:
            return None, str(e)
    if key == "speech.engine":
        try:
            return engines.normalize_engine(value), None
        except ValueError as e:
            return None, str(e)
    if key == "speech.server_url":
        s = str(value or "").strip()
        if not s or s.lower() in ("default", "none"):
            return "", None
        try:
            return engines.loopback_url(s), None
        except engines.SpeechError as e:
            return None, e.message
    if key == "speech.microphone":
        s = " ".join(str(value or "").split())
        if s.lower() in ("default", "system default", "the default", "none", "auto"):
            s = ""
        return (s, None) if len(s) <= 200 else (None, "speech.microphone is too long.")
    if key == "speech.act_early":
        s = str(value).strip().lower()
        return (s, None) if s in ACT_EARLY else (None, f"speech.act_early must be one of {', '.join(ACT_EARLY)}.")
    if key in ("speech.end_silence_ms", "speech.early_pause_ms"):
        try:
            n = int(round(float(str(value).strip().removesuffix("ms").strip())))
        except (TypeError, ValueError):
            return None, f"{key} must be a number of milliseconds."
        lo, hi = (300, 3000) if key.endswith("end_silence_ms") else (100, 1500)
        return (n, None) if lo <= n <= hi else (None, f"{key} must be between {lo} and {hi} ms.")
    if key == "speech.end_on_hum_ms":
        try:
            n = int(float(str(value).split()[0]))
        except (TypeError, ValueError, IndexError):
            return None, "speech.end_on_hum_ms must be a number of milliseconds."
        return (n, None) if n == 0 or 300 <= n <= 5000 else (None, "speech.end_on_hum_ms must be 0 (off) or 300 to 5000.")
    if key == "voice.name":
        s = str(value).strip().lower().replace(" ", "-")
        # caramel-2-*: the voice Nova had until 19 Dec 2026; a saved one becomes the default
        s = {"male": "javert", "man": "javert", "female": "alba", "woman": "alba", "default": "alba",
             "caramel-2-male": "alba", "caramel-2-female": "alba"}.get(s, s)
        return (s, None) if s in VOICES else (None, f"voice.name must be one of {', '.join(VOICES)}.")
    if key == "voice.output":
        s = {"untouched": "clean", "natural": "clean", "plain": "clean", "processed": "call", "echo": "call",
             "echo cancelled": "call", "default": "auto"}.get(str(value).strip().lower(), str(value).strip().lower())
        return (s, None) if s in ("auto", "clean", "call") else (None, "voice.output must be auto, clean or call.")
    if key == "voice.rate":
        words = {"slow": 0.85, "slower": 0.85, "normal": 1.0, "fast": 1.15, "faster": 1.15}
        s = str(value).strip().lower().rstrip("x")
        try:
            n = words[s] if s in words else float(s.rstrip("%")) / (100 if s.endswith("%") else 1)
        except ValueError:
            return None, "voice.rate must be a number like 1.0 (normal) or 1.2 (faster)."
        return (round(n, 2), None) if RATE_MIN <= n <= RATE_MAX else \
            (None, f"voice.rate must be between {RATE_MIN} and {RATE_MAX}.")
    if group == "hotkeys" and leaf in hotkeys.SLOTS:
        hk = dict(((current or {}).get("hotkeys") or DEFAULTS["hotkeys"]))
        val, err, _warn = hotkeys.check(leaf, value, hk)
        return (None, err) if err else (val, None)
    return None, f"{key} cannot be changed this way."


def describe(s: dict) -> str:
    """One plain paragraph for the system prompt and for reading aloud."""
    sp, vo, hk = s.get("speech") or {}, s.get("voice") or {}, s.get("hotkeys") or {}
    try:
        eng = engines.resolve(sp.get("engine"), sp.get("language"))
        lang = engines.language_name(sp.get("language"))
    except Exception:
        eng, lang = sp.get("engine"), sp.get("language")
    parts = [f"Hearing: {lang}, speech engine {eng}, microphone {sp.get('microphone') or 'system default'}.",
             f"Spoken replies {'on' if vo.get('replies', True) else 'off'}, voice {vo.get('name')}, speed {vo.get('rate')}.",
             "Voice engine " + {"auto": "cloud when its key exists, else this Mac", "local": "this Mac"}.get(
                 str(vo.get('engine') or 'local'), str(vo.get('engine'))) + (f", cloud voice {vo.get('cloud_voice')}"
                                                                      if vo.get('cloud_voice') else "") + ".",
             ("Speech without the wake word goes to a quick decision (for you or not)."
              if (sp.get('decide') or 'model') == 'model' else "Speech without the wake word is ignored.")]
    li = s.get("listening") or {}
    idle = li.get("active_idle_min", 10)
    if (li.get("mode") or "passive") == "active":
        parts.append("Listening to everything right now: every utterance is for you, no wake word needed"
                     + (f"; back to only when called after {idle} minutes of quiet or when the conversation ends."
                        if idle else "; it stays that way until changed."))
    else:
        parts.append("Listening only when called (the wake word, or speech the quick check says is for you).")
    try:
        talk = hotkeys.Shortcut.parse(str(hk.get("talk") or "")) or hotkeys.DEFAULT_TALK
        open_ = hotkeys.Shortcut.parse(str(hk.get('open') or ''))
        if hk.get("enabled", True):
            lead = (f"Tap {talk.words} to switch between listening to everything and only when called, hold it to "
                    f"talk" if talk.is_solo else f"Hold {talk.display} to talk")
            parts.append(lead + (f", {open_.display} opens the Nova window" if open_ else "") + ".")
    except Exception:
        pass
    return " ".join(parts)
