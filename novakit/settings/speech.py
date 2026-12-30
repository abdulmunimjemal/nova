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

from typing import Any
from novakit.settings import schema, values
from novakit.settings.schema import S, External, section

LISTEN_MODES = ("passive", "active")
# The model's ready-made voices (kyutai/tts-voices lists each licence) and the pitch of each, the median over six spoken
# sentences in Hz, measured 31 Dec 2026 with scripts/voice_samples.py. Never go by a voice's name: measure.
VOICE_HZ = {"alba": 126, "javert": 88, "cosette": 188, "fantine": 203}
VOICES = tuple(VOICE_HZ)
DEFAULT_VOICE = "fantine"
HIGH_FROM_HZ = 165                     # about where lower and higher speaking voices part
VOICE_ENGINES = ("auto", "openrouter", "openai", "local")
ACT_EARLY = ("off", "stop", "work")
RATE_MIN, RATE_MAX = 0.7, 1.4


def voice_range(name: str | None) -> str:
    """"low" or "high": which default look goes with a voice (parts.json "looks"). Unknown: the default voice's."""
    return "high" if VOICE_HZ.get(name, VOICE_HZ[DEFAULT_VOICE]) >= HIGH_FROM_HZ else "low"
_ID = values.matching(r"[A-Za-z0-9._:/@+\-]{0,120}", "a model or voice id like elevenlabs/eleven-flash-v2.5")

# The speech engines know their languages and the loopback rule, the talk key knows which shortcuts clash: those
# rules are registered by the code they protect (External; novakit/settings/registry.py).
SETTINGS = (
    *section(
        "Hearing and speaking",
        S("speech.language", "en", External("novakit.voice.listen.engines"),
          'The language you speak, a hint for the engine ("auto" detects it).'),
        S("speech.engine", "auto", External("novakit.voice.listen.engines"),
          "The hearing engine: auto, fluid-pro, parakeet-v2, parakeet-v3, canary-180m, whisper-small, whisper-turbo, whisper-local or openai."),
        S("speech.clean_mode", True, values.on_off, "fluid-pro: drop fillers (um) and repeated words."),
        S("speech.server_url", "", External("novakit.voice.listen.engines"),
          "The whisper-local server (this Mac only); empty is http://127.0.0.1:8178/v1."),
        S("speech.microphone", "", values.line(200, "a device name or ID", empty=True),
          "Device name or ID; empty is the system default (unplugged: the default)."),
        # Another app records (a call, a dictation): close Nova's microphone, the talk key opens it while it is held |
        # listen: beside that app, without call processing, so "Hey Nova" works then too.
        S("speech.when_mic_in_use", "close", values.choice("close", "listen"),
          "Another app records: close Nova's microphone (the talk key opens it), or listen beside it."),
        S("speech.partials", True, values.on_off, "Transcribe while you talk (captions, acting early)."),
        # What may run before the user finishes the sentence (novakit/app/ahead.py; since 19 Dec 2026).
        S("speech.act_early", "work", values.choice(*ACT_EARLY),
          "What may run before you finish: off, stop (only an order to stop) or work (also each complete part of a request)."),
        S("speech.model_idle_s", 1800, values.zero_or(30, 86400),
          "Seconds unused before the local decider and the voice are let go; 0 keeps them loaded."),
        S("speech.end_on_hum_ms", 750, values.zero_or(300, 5000),
          "A steady hum this long after speech ends the utterance; 0 is off."),
        # Freefall audio/vad.py hangover_ms 500: shorter cut off words said after a short pause (measured).
        S("speech.end_silence_ms", 500, values.number(300, 3000, int), "Silence that ends what you say, in milliseconds."),
        # 120 since 24 Dec 2026 (was 190): with sure_silence_ms the end of a sentence the local model is sure of comes
        # about 45 ms sooner (stage_bench ears, d1: 331 to 286 ms median, all words right).
        S("speech.early_pause_ms", 120, values.number(100, 1500, int),
          "Quiet that starts the early transcript and the turn check, in milliseconds."),
        # A sentence the local model is sure has ended (turn.py SURE_P) ends after this much silence.
        S("speech.sure_silence_ms", 200, values.number(150, 3000, int),
          "Silence that ends a sentence the local model is sure has ended, in milliseconds."),
        S("speech.turn", "model", values.choice("model", "silence"),
          "model: the local model hears whether the sentence is finished; silence: always end_silence_ms."),
        # Asleep, speech without the wake word (novakit/brain/decide/heard_gate.py).
        S("speech.decide", "wake", values.choice("model", "wake"),
          "Asleep, speech without the wake word: wake ignores it (stays on this Mac); model sends its text to the provider to decide."),
        S("speech.decide_awake", "parallel", values.choice("parallel", "first"),
          "Awake, no name: parallel starts the brain and holds the words until the verdict; first waits for it."),
        S("speech.decide_threshold", 0.5, values.number(0.05, 0.95), "Probability from which words are for Nova (awake)."),
        S("speech.decide_threshold_asleep", 0.65, values.number(0.05, 0.95),
          "The same, asleep: a wrong yes talks over the room, so a higher bar."),
        S("speech.decide_min_words", 2, values.number(0, 20, int), "Shorter utterances are not sent for a verdict."),
        S("speech.decide_max_per_min", 20, values.number(0, 120, int), "At most this many verdicts a minute; the rest follow the wake word rule."),
        S("speech.decide_timeout_s", 2.5, values.number(0.5, 10.0), "No verdict in time: the wake word rule for that utterance."),
        S("speech.voice_id", "hint", values.choice("hint", "gate"),
          "hint: voice ID is context for the decision; gate: other voices are dropped."),
    ),
    *section(
        "Hearing and speaking",
        S("voice.replies", True, values.on_off, "Speak replies out loud (off: written in the Nova window only)."),
        S("voice.name", DEFAULT_VOICE, values.choice(*VOICES), "Which voice: alba, javert, cosette or fantine."),
        S("voice.rate", 1.0, values.number(RATE_MIN, RATE_MAX), "Speaking speed, 0.7 to 1.4."),
        S("voice.feelings", True, values.on_off, "The voice takes a gentle tone of the line's feeling (brighter when happy, softer when sad)."),
        # The loudest Nova speaks, as a place on the Mac's volume slider (novakit/voice/speak/loudness.py).
        S("voice.volume", 100, values.number(0, 100, int),
          "The loudest Nova speaks, as a place on the Mac's volume slider; 100 is as loud as the Mac."),
        S("voice.output", "auto", values.choice("auto", "clean", "call"),
          "auto: clean on headphones, echo-cancelled on speakers; or always clean or call."),
        # Which voice speaks (novakit/voice/speak/cloud.py). Any cloud failure falls back to this Mac's voice for that sentence.
        S("voice.engine", "local", values.choice(*VOICE_ENGINES),
          "local: this Mac; auto: the cloud voice whose key exists; openrouter or openai: that cloud voice."),
        S("voice.cloud_model", "", _ID, "The cloud voice model; empty is the engine's default."),
        S("voice.cloud_voice", "", _ID, "The cloud voice; empty is the engine's default."),
        S("voice.cloud_timeout_s", 3.0, values.number(1.0, 20.0), "No audio this soon: this sentence in this Mac's voice."),
        S("voice.cloud_retry_s", 60, values.number(0, 3600, int), "After a failure, this Mac's voice for this long before trying again."),
        S("voice.cloud_rate", 0, values.zero_or(8000, 96000), "Sample rate of the cloud audio; 0 is from the reply."),
        S("hotkeys.enabled", True, values.on_off, "The keyboard shortcuts."),
        # The talk key. A modifier on its own (rightoption, rightcmd, rightcontrol, fn): a tap switches between
        # listening to everything and only when called, a hold is push to talk. A combination: hold to talk.
        S("hotkeys.talk", "rightoption", External("novakit.voice.listen.hotkeys"),
          "The talk key: a tap switches listening mode, a hold is push to talk."),
        S("hotkeys.tap_ms", 350, values.number(150, 1000, int), "A press of the talk key shorter than this is a tap."),
        S("hotkeys.open", "shift+cmd+space", External("novakit.voice.listen.hotkeys"), "Opens the Nova window; empty is none."),
        S("hotkeys.stop", "", External("novakit.voice.listen.hotkeys"), "An extra stop key (Esc twice always stops); empty is none."),
        S("hotkeys.meeting_say", "control+option+cmd+w", External("novakit.voice.listen.hotkeys"), "In a meeting: what do I say."),
        S("hotkeys.meeting_catch_up", "control+option+cmd+u", External("novakit.voice.listen.hotkeys"), "In a meeting: what did I miss."),
        S("hotkeys.meeting_panel", "control+option+cmd+m", External("novakit.voice.listen.hotkeys"), "Show or hide the meeting window."),
        S("hotkeys.keyboard_confirm", True, values.on_off, "Return is yes and Esc is no while Nova waits for a spoken yes."),
        S("hotkeys.talk_moved", False, values.on_off, "Set once the input-source clash was handled on this Mac."),
        S("hotkeys.talk_key_updated", False, values.on_off, "Set once an old default talk key moved to Right Option."),
        # How Nova listens (novakit/voice/listen/listen_mode.py).
        S("listening.mode", "passive", values.choice(*LISTEN_MODES),
          "passive: the wake word; active: everything heard is for Nova."),
        S("listening.active_idle_min", 10, values.number(0, 240, values.whole_or_float),
          "Active goes back to passive after this many quiet minutes; 0 is never."),
    ),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
HOTKEY_SLOTS = tuple(s.key.split(".", 1)[1] for s in SETTINGS if s.key.startswith("hotkeys.") and isinstance(s.read, External))
MEETING_SLOTS = tuple(k for k in HOTKEY_SLOTS if k.startswith("meeting_"))
