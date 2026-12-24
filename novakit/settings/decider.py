"""Settings for the local decision model (merged into settings.DEFAULTS). Every one is changeable by voice.

decider.mode           off: nothing runs. shadow: a small model on this Mac makes the router's decision alongside
                       the cloud router, never changes what Nova does, and both answers are logged to
                       <data>/decider/shadow.jsonl (agreement, speed, and examples to teach it later)
decider.model          the local model (a Hugging Face repo already downloaded, or a folder on this Mac)
decider.early_prefill  read the front app into the local model when speech starts, so its decision is ready
                       the moment the request is heard (off: it reads it after the cloud router answers)
decider.log_mb         the shadow log's size before it rotates (the previous file is kept as shadow.1.jsonl)
decider.intent         live (default): short utterances get a quick local intent (stop, yes, no, sleep, command,
                       question, other); a sure stop or sleep while Nova talks or works acts at once, and speech
                       surely not for Nova is dropped before the cloud check. shadow: only logged. off: not asked
decider.intent_model   the local model for the intent (the same as decider.model by default, so one model is loaded;
                       when they differ the intent's model is loaded and the router comparison waits)
decider.intent_threshold  how sure the intent must be before stop or sleep acts on it (0.5 to 0.99)
decider.steps          live (default): a request that is one simple step (open an app, scroll, a button, a menu command, a task
                       it has learned) is done by the local model at once, with no cloud call. off: the bigger model does it all
decider.past_cut       how sure the local model must be that the words refer to something from before (a person, a thing,
                       an earlier conversation) before the history is searched along with the request, so the model gets the
                       matches at once instead of searching first (0 to 1; 1 never searches ahead)
decider.see_cut        how sure the local model must be that the words are about what is on the screen ("is this a good
                       deal", "haha look at this") before a picture of the screen goes with them, chat included (0 to 1;
                       1 never sends one this way)
decider.learn          on (default): it learns from how its steps went which ones to do itself and which to hand to the bigger
                       model (novakit/brain/decide/handover.py; numbers only, on this Mac). off: the same limit for every step
"""
from __future__ import annotations

import re
from typing import Any

DEFAULT_MODEL = "LiquidAI/d1-2B-MLX-4bit"         # the one decision model: it answers from a list, about 1 GB of memory
OLD_MODELS = tuple(f"mlx-community/Qwen3-{size}-4bit" for size in ("0.6B", "1.7B", "4B"))     # defaults before 19 Dec 2026
MODES = ("off", "shadow")
INTENT_MODES = ("off", "shadow", "live")
STEP_MODES = ("off", "live")

DEFAULTS: dict[str, Any] = {
    "decider": {"mode": "shadow", "model": DEFAULT_MODEL, "early_prefill": True, "log_mb": 20,
                "intent": "live", "intent_model": DEFAULT_MODEL, "intent_threshold": 0.85, "steps": "live",
                "learn": True, "past_cut": 0.5, "see_cut": 0.5},
}

_MODE_WORDS = {"off": "off", "no": "off", "none": "off", "disable": "off", "disabled": "off", "stop": "off",
               "false": "off", "never": "off", "shadow": "shadow", "on": "shadow", "yes": "shadow",
               "true": "shadow", "enable": "shadow", "enabled": "shadow", "watch": "shadow", "compare": "shadow",
               "log": "shadow", "logging": "shadow", "shadow mode": "shadow", "alongside": "shadow"}
_MODEL_WORDS = dict.fromkeys(("default", "best", "usual", "normal", "built in", "d1", "liquid"), DEFAULT_MODEL)
_INTENT_WORDS = {"live": "live", "on": "live", "yes": "live", "true": "live", "enable": "live",
                 "enabled": "live", "use it": "live", "act": "live", "decide": "live",
                 "shadow": "shadow", "watch": "shadow", "log": "shadow", "logging": "shadow", "compare": "shadow",
                 "only log": "shadow", "off": "off", "no": "off", "none": "off", "false": "off",
                 "disable": "off", "disabled": "off", "never": "off"}
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,95}/[A-Za-z0-9][A-Za-z0-9._\-]{0,95}$")
_ON = ("true", "yes", "on", "1", "enable", "enabled")
_OFF = ("false", "no", "off", "0", "disable", "disabled")


def owns(key: str) -> bool:
    return key.split(".", 1)[0] == "decider"


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = " ".join(str(value if value is not None else "").strip().split())
    low = s.lower()
    if key == "decider.mode":
        m = _MODE_WORDS.get(low.removesuffix(" mode"), low)
        return (m, None) if m in MODES else (None, "decider.mode must be off or shadow.")
    if key == "decider.intent":
        m = _INTENT_WORDS.get(low.removesuffix(" mode"), low)
        return (m, None) if m in INTENT_MODES else (None, "decider.intent must be off, shadow or live.")
    if key == "decider.steps":
        m = {"shadow": "off"}.get(_INTENT_WORDS.get(low, low), _INTENT_WORDS.get(low, low))
        return (m, None) if m in STEP_MODES else (None, "decider.steps must be on or off.")
    if key == "decider.intent_threshold":
        try:
            n = float(low.rstrip("%").split()[0])
        except (TypeError, ValueError, IndexError):
            return None, f"{key} must be a number between 0.5 and 0.99."
        n = n / 100 if n > 1 else n
        return (round(n, 3), None) if 0.5 <= n <= 0.99 else (None, f"{key} must be between 0.5 and 0.99.")
    if key in ("decider.past_cut", "decider.see_cut"):
        try:
            n = float(low.rstrip("%").split()[0])
        except (TypeError, ValueError, IndexError):
            return None, f"{key} must be a number between 0 and 1."
        n = n / 100 if n > 1 else n
        return (round(n, 3), None) if 0 <= n <= 1 else (None, f"{key} must be between 0 and 1.")
    if key in ("decider.model", "decider.intent_model"):
        low = low.removeprefix("the ").removesuffix(" model").removesuffix(" one").strip()
        if low in _MODEL_WORDS:
            return _MODEL_WORDS[low], None
        if s.startswith(("/", "~")) and len(s) <= 500:
            return s, None
        return (s, None) if _REPO.match(s) else \
            (None, f"{key} must be a model repo like {DEFAULT_MODEL}, or a folder on this Mac.")
    if key in ("decider.early_prefill", "decider.learn"):
        if isinstance(value, bool):
            return value, None
        if low in _ON:
            return True, None
        if low in _OFF:
            return False, None
        return None, f"{key} must be on or off."
    if key == "decider.log_mb":
        try:
            n = float(low.replace("mb", "").split()[0])
        except (TypeError, ValueError, IndexError):
            return None, f"{key} must be a number of megabytes."
        return (n, None) if 1 <= n <= 500 else (None, f"{key} must be between 1 and 500 megabytes.")
    return None, f"{key} cannot be changed this way."


def config(settings) -> dict:
    """{"mode", "model", "early_prefill", "log_bytes", "intent", "intent_model", "intent_threshold", "steps", "learn",
    "load_model"} from a Settings object or a plain dict; safe defaults on any
    error, so a broken settings file never turns the decider into a problem."""
    d = DEFAULTS["decider"]
    try:
        s = settings.get() if hasattr(settings, "get") and not isinstance(settings, dict) else (settings or {})
        c = s.get("decider") or {}
    except Exception:
        c = {}
    mode = str(c.get("mode") or d["mode"]).strip().lower()
    model = str(c.get("model") or "").strip() or d["model"]
    try:
        mb = max(1.0, min(500.0, float(c.get("log_mb", d["log_mb"]))))
    except (TypeError, ValueError):
        mb = float(d["log_mb"])
    intent = str(c.get("intent") or d["intent"]).strip().lower()
    intent = intent if intent in INTENT_MODES else d["intent"]
    imodel = str(c.get("intent_model") or "").strip() or model      # unset (a plain dict): the same model
    try:
        th = max(0.5, min(0.99, float(c.get("intent_threshold", d["intent_threshold"]))))
    except (TypeError, ValueError):
        th = float(d["intent_threshold"])
    mode = mode if mode in MODES else d["mode"]
    # One model is loaded: the intent's when it is on, else the router comparison's.
    steps = "off" if str(c.get("steps") or d["steps"]).strip().lower() == "off" else "live"
    load = imodel if intent != "off" or steps == "live" else model if mode != "off" else ""
    return {"mode": mode, "model": model,
            "early_prefill": bool(c.get("early_prefill", d["early_prefill"])), "log_bytes": int(mb * 1024 * 1024),
            "intent": intent, "intent_model": imodel, "intent_threshold": th, "steps": steps,
            "learn": bool(c.get("learn", d["learn"])), "load_model": load}
