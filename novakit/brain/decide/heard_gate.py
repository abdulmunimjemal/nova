"""Is this for us? A quick decision on every utterance Nova hears, before the brain sees it.

Off by default, since it sends what is said near the Mac to the provider (setting speech.decide: "wake" ignores speech
without the wake word while Nova is asleep). With "model" every utterance is transcribed on this Mac and the text goes to the fast decision model
(fast_model.model through the chosen provider, novakit/brain/decide/decide.py) with short context:

  - Nova's last line, whether it asked a question, and how long ago;
  - the last few turns of the conversation;
  - whether Nova is awake (in a conversation) or asleep;
  - the voice ID hint (owner, someone else, or unknown), when voice ID is set up;
  - the user's name, and whether the words came close to "Hey Nova".

It answers a probability that the words are meant for Nova. Only "for us" goes to the brain; the rest is
logged as a word count (never the words) and Nova stays silent.

Fast paths that skip the decision: "Hey Nova ..." (the wake word), push to talk, the command box, the
answer to a question Nova asked in the last 45 seconds (screen_run.round_queue's rule), and active listening
(listening.mode "active": everything heard is for Nova, so no decision call is made at all).

When Nova is awake (the follow-up window after a reply), speech without the name keeps the existing check in
screen_run.round_queue, which runs in parallel with the brain and holds its words until the verdict
(speech.decide_awake "parallel", about 0.6 s faster). "first" decides before the brain starts instead, so
nothing reaches the brain unless it is for Nova.

Cost guard: fewer than speech.decide_min_words words and more than
speech.decide_max_per_min decisions a minute are not sent; they follow the old wake-word rule.
If the decision fails or times out, the old rule applies (no wake word: ignored) and after three failures
in a row the mascot shows the problem, so Nova never goes silent without saying why.

speech.voice_id "hint" (default): voice ID is context for the decision, not a hard gate. "gate": speech in
another voice is dropped before anything else, as before.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from novakit.brain.decide import decide as decide_mod
from novakit.brain.providers import runtime_errors

DECIDE_MODES = ("model", "wake")
AWAKE_MODES = ("parallel", "first")
VOICE_ID_MODES = ("hint", "gate")
JUST_ASKED_S = 30                 # what the owner says right after Nova spoke is a reply: the model judges it, not the quick check
FAILS_BEFORE_PROBLEM = 3
MAX_TEXT = 600                    # characters of one utterance sent to the decision model
TURNS = 6                         # recent messages of the conversation in the context
TURN_CHARS = 160

DEFAULTS = {"decide": "wake", "decide_awake": "parallel", "decide_threshold": 0.5, "decide_threshold_asleep": 0.65,
            "decide_min_words": 2,
            "decide_max_per_min": 20, "decide_timeout_s": 2.5, "voice_id": "hint"}

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)


@dataclass
class Verdict:
    for_us: bool
    p: float | None = None
    ms: float = 0.0
    reason: str = ""             # model | wake | too short | busy room | no verdict | off


def config(settings) -> dict:
    """speech.decide* and speech.voice_id with safe defaults (a broken settings file keeps the defaults)."""
    try:
        sp = (settings.get() or {}).get("speech") or {}
    except Exception:
        sp = {}
    out = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in sp and sp[k] is not None:
            out[k] = sp[k]
    if out["decide"] not in DECIDE_MODES:
        out["decide"] = DEFAULTS["decide"]
    if out["decide_awake"] not in AWAKE_MODES:
        out["decide_awake"] = DEFAULTS["decide_awake"]
    if out["voice_id"] not in VOICE_ID_MODES:
        out["voice_id"] = DEFAULTS["voice_id"]
    return out


def just_asked(said_last: str, said_at: float, now: float | None = None) -> bool:
    """Nova spoke a moment ago, so what comes now is most likely a reply to it. Not only after a question mark:
    "tell me when you have prayed" asks for an answer as much as a question does. The model, with the whole
    conversation, still stays quiet when it was not said to Nova."""
    now = time.time() if now is None else now
    return bool(said_last and now - (said_at or 0.0) < JUST_ASKED_S)


def needs_check(cfg: dict, *, awake: bool, named: bool, near: bool, ptt: bool, typed: bool,
                during_speech: bool = False, asked: bool = False, active: bool = False, stranger: bool = False) -> bool:
    """Does this utterance go to the decision model before the brain? Pure, for tests. active: listening to
    everything (listening.mode, novakit/voice/listen/listen_mode.py): every utterance is for Nova, nothing is decided.
    stranger: the voice is not the owner's: decided before anything is done, also right after a question of Nova's."""
    if active or named or ptt or typed:
        return False
    if not awake and not near:
        return cfg.get("decide") == "model"           # asleep, no wake word: ignored, or the model decides
    if stranger:
        return True
    if awake and not near and cfg.get("decide_awake") == "first" and not asked and not during_speech:
        return True
    return False


def words(text: str) -> list[str]:
    return _WORD.findall((text or "").lower())


def voice_hint_text(hint) -> str:
    return {"owner": "the voice matches the owner", "other": "the voice does NOT match the owner",
            }.get(hint, "unknown (voice ID not set up or not checked)")


def state_for(nova, awake: bool | None = None, voice: str | None = None, near: bool = False,
              now: float | None = None, user: str = "") -> dict:
    """The decision's context from a running Nova (every field optional, never raises)."""
    now = time.time() if now is None else now
    st: dict = {"assistant": "Nova, a voice assistant on the owner's Mac (it hears through an always-on microphone)",
                "owner": user or "the owner"}
    heard = getattr(nova, "_heard", None) or {}
    if awake is None:
        awake = bool(heard.get("awake", now < getattr(nova, "awake_until", 0.0)))
    st["nova_state"] = "awake: in a conversation with the owner" if awake else "asleep: nobody has spoken to it lately"
    said = list(getattr(nova, "recent_said", None) or [])
    last = said[-1] if said else ""
    at = float(getattr(nova, "_said_at", 0.0) or 0.0)
    st["nova_last_line"] = last[-300:] or "(nothing yet)"
    st["nova_asked_a_question"] = bool(last.strip().endswith("?"))
    st["seconds_since_nova_spoke"] = int(now - at) if at else None
    st["voice_id"] = voice_hint_text(voice if voice is not None else heard.get("voice"))
    if near:
        st["wake_word"] = "the words came close to 'Hey Nova' but did not match it"
    other = _other_listener(nova)
    if other:
        st["microphone"] = (f"the app {other} is recording from the microphone right now too: without the assistant's name the words "
                            "are most likely spoken to that app")
    turns = []
    try:
        brain = getattr(nova, "brain", None)
        # after an idle close the conversation lives on in memory under the closed session
        sid = getattr(brain, "session_id", None) or getattr(brain, "_continue_from", None)
        if sid:
            for m in brain.store.session_messages(sid)[-TURNS:]:
                role = m.get("role")
                text = " ".join(str(m.get("text") or "").split())
                if role in ("user", "nova") and text:
                    turns.append(f"{'owner' if role == 'user' else 'Nova'}: {text[:TURN_CHARS]}")
    except Exception:
        pass
    st["recent_turns"] = turns
    return st


def _other_listener(nova) -> str:
    try:
        return nova.other_listener()
    except Exception:
        return ""


class Gate:
    """The decision before the brain: cost guard, rate limit, verdict, and a failure count for the mascot."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.sent: deque = deque()
        self.fails = 0
        self.lock = threading.Lock()
        self.stats = {"sent": 0, "for_us": 0, "skipped": 0, "failed": 0}

    def check(self, decider, text: str, state: dict, cfg: dict, log=None, awake: bool = False) -> Verdict:
        if cfg.get("decide") != "model" and not awake:
            return Verdict(False, reason="wake")
        w = words(text)
        if len(w) < int(cfg.get("decide_min_words") or 0):
            self.stats["skipped"] += 1
            return Verdict(False, reason="too short")
        now = self.clock()
        with self.lock:
            while self.sent and now - self.sent[0] > 60:
                self.sent.popleft()
            if len(self.sent) >= int(cfg.get("decide_max_per_min") or 0):
                self.stats["skipped"] += 1
                return Verdict(False, reason="busy room")
            self.sent.append(now)
        self.stats["sent"] += 1
        t0 = time.perf_counter()
        p = decide_mod.probability(decider, decide_mod.question("for_us"), text=(text or "")[:MAX_TEXT], state=state,
                                   timeout_s=float(cfg.get("decide_timeout_s") or 2.5), log=log)
        ms = (time.perf_counter() - t0) * 1000
        if p is None:
            self.fails += 1
            self.stats["failed"] += 1
            return Verdict(False, None, ms, "no verdict")
        self.fails = 0
        yes = p >= threshold(cfg, awake)
        self.stats["for_us"] += int(yes)
        return Verdict(yes, p, ms, "model")


def threshold(cfg: dict, awake: bool) -> float:
    """Asleep, a false "for us" makes Nova talk over the room, so the bar is higher (bench/heard_gate_bench.py:
    the wrong yeses came at 0.60, the real requests it missed at 0.45, 16 Dec 2026)."""
    key = "decide_threshold" if awake else "decide_threshold_asleep"
    try:
        return float(cfg.get(key) or DEFAULTS[key])
    except (TypeError, ValueError):
        return DEFAULTS[key]


GATE = Gate()


def check(nova, text: str, awake: bool, voice: str | None = None, near: bool = False, log=print,
          user: str = "") -> Verdict:
    """Run the decision for a running Nova: settings, context, verdict, log line and mascot problem."""
    brain = getattr(nova, "brain", None)
    cfg = config(getattr(brain, "settings", None) or nova._settings())
    decider = getattr(brain, "decider", None)
    v = GATE.check(decider, text, state_for(nova, awake=awake, voice=voice, near=near, user=user), cfg, log=log,
                   awake=awake)
    n = len(words(text))
    if v.reason == "model":
        log(f"  ({'for me' if v.for_us else 'not for me'}, p={v.p:.2f}, decided in {v.ms:.0f} ms, {n} words)")
    elif v.reason == "no verdict":
        log(f"  (ignored speech, no wake word, {n} words: the decision did not answer in {v.ms:.0f} ms)")
    else:
        log(f"  (ignored speech, no wake word, {n} words: {v.reason})")
    try:
        err = getattr(decider, "last_error", None) if v.reason == "no verdict" else None
        if err is not None and _account_problem(nova, decider, err):
            pass                       # a refused key, no credit or offline: said once, in plain words
        elif v.reason == "no verdict" and GATE.fails >= FAILS_BEFORE_PROBLEM:
            nova.problem("decide", "My check of who you are talking to is not answering, so only Hey Nova works now")
        elif v.reason == "model":
            nova.problem("decide", None)
    except Exception:
        pass
    return v


def _account_problem(nova, decider, err) -> bool:
    """The decision model's key or credit problem (novakit/brain/providers/runtime_errors.py): the mascot shows it with the fix,
    it is said once, and that provider is not asked again for ten minutes. True when it was one."""
    try:
        vendor = str(decider.vendor_fn() or "anthropic")
    except Exception:
        vendor = str(getattr(getattr(nova, "keys", None), "vendor", "") or "anthropic")
    return runtime_errors.report(nova, "decide", vendor, err, codes=runtime_errors.LASTING_CODES) is not None


def voice_check(vid, audio, during_speech: bool, mode: str, log=print, user: str = "the owner"):
    """(drop, hint) for one utterance. "gate": another voice is dropped (the old rule). "hint": nothing is
    dropped; the hint goes to the decision, and only when there was enough speech to be sure. A voice ID error drops the utterance only in gate mode."""
    try:
        v = vid.verify(audio, threshold=vid.barge_in_threshold if during_speech else None)
    except Exception as e:
        if mode == "gate":
            log(f"  (voice ID error: {type(e).__name__}; ignoring this utterance to be safe)")
            return True, "unknown"
        return False, "unknown"
    if not v.get("is_owner"):
        if mode == "gate":
            log(f"  (ignored, not {user}'s voice, score {v.get('score', 0.0):.2f})")
            return True, "other"
        return False, "other" if v.get("confident", True) else "unknown"
    try:
        threading.Thread(target=vid.adapt, args=(audio, v["score"]), daemon=True).start()
    except Exception:
        pass
    return False, "owner"
