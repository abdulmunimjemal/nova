"""Settings for the local decision model (merged into settings.DEFAULTS). Every one is changeable by voice.

decider.model          the local model (a Hugging Face repo already downloaded, or a folder on this Mac)
decider.log_mb         the intent log's size before it rotates (<data>/decider/shadow.jsonl; the previous file is kept
                       as shadow.1.jsonl)
decider.intent         live (default): short utterances get a quick local intent (stop, yes, no, sleep, command,
                       question, other); a sure stop or sleep while Nova talks or works acts at once, and speech
                       surely not for Nova is dropped before the cloud check. shadow: only logged. off: not asked
decider.intent_model   the local model for the intent (the same as decider.model by default, so one model is loaded)
decider.intent_threshold  how sure the intent must be before stop or sleep acts on it (0.5 to 0.99)
decider.intent_accept  how sure the intent must be that speech is for Nova (not "other") before the cloud check is skipped
                       for it (0.8 to 0.999, default 0.95); anything less sure goes to the cloud check as before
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
from novakit.settings import schema, values
from novakit.settings.schema import S, section

DEFAULT_MODEL = "LiquidAI/d1-2B-MLX-4bit"         # the one decision model: it answers from a list, about 1 GB of memory
OLD_MODELS = tuple(f"mlx-community/Qwen3-{size}-4bit" for size in ("0.6B", "1.7B", "4B"))     # defaults before 19 Dec 2026
INTENT_MODES = ("off", "shadow", "live")
STEP_MODES = ("off", "live")

_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,95}/[A-Za-z0-9][A-Za-z0-9._\-]{0,95}$")


def _model(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """A Hugging Face repo, or a folder on this Mac; empty is the default model."""
    s = str(value if value is not None else "").strip()
    if not s:
        return DEFAULT_MODEL, None
    if (s.startswith(("/", "~")) and len(s) <= 500) or _REPO.match(s):
        return s, None
    return None, f"{key} must be a model repo like {DEFAULT_MODEL}, or a folder on this Mac."


SETTINGS = section(
    "The model",
    S("decider.model", DEFAULT_MODEL, _model, "The local model (a Hugging Face repo already downloaded, or a folder on this Mac)."),
    S("decider.log_mb", 20, values.number(1, 500), "Megabytes the intent log grows before it rotates."),
    S("decider.intent", "live", values.choice(*INTENT_MODES),
      "live: a quick local intent for short speech (a sure stop or sleep acts at once); shadow: only logged; off."),
    S("decider.intent_model", DEFAULT_MODEL, _model, "The local model for the intent; empty is decider.model."),
    S("decider.intent_threshold", 0.85, values.fraction(0.5, 0.99), "How sure the intent must be before stop or sleep acts on it."),
    S("decider.intent_accept", 0.95, values.fraction(0.8, 0.999),
      "How sure the intent must be that speech is for Nova before the cloud check is skipped for it."),
    S("decider.steps", "live", values.choice(*STEP_MODES),
      "live: one simple step is done by the local model at once, with no cloud call; off: the bigger model does it all."),
    S("decider.learn", True, values.on_off, "Learn from how steps went which to do itself (numbers only, on this Mac)."),
    S("decider.past_cut", 0.5, values.fraction(0, 1),
      "How sure the local model must be that the words refer to something from before for the history to be searched ahead (1 never)."),
    S("decider.see_cut", 0.5, values.fraction(0, 1),
      "How sure it must be that the words are about the screen for a picture to go with them (1 never)."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)


def config(settings) -> dict:
    """{"model", "log_bytes", "intent", "intent_model", "intent_threshold", "intent_accept", "steps", "learn",
    "load_model"} from a Settings object or a plain dict, every value checked (a bad one is the default), so a broken
    settings file never turns the decider into a problem."""
    saved = values.read(settings).get("decider") or {}
    c = {}
    for leaf, default in DEFAULTS["decider"].items():
        v, err = validate(f"decider.{leaf}", saved.get(leaf, default))
        c[leaf] = default if err else v
    c["intent_model"] = c["intent_model"] if str(saved.get("intent_model") or "").strip() else c["model"]
    # One model is loaded, when anything asks it.
    load = c["intent_model"] if c["intent"] != "off" or c["steps"] == "live" else ""
    return {"model": c["model"],
            "log_bytes": int(c["log_mb"] * 1024 * 1024), "intent": c["intent"], "intent_model": c["intent_model"],
            "intent_threshold": c["intent_threshold"], "intent_accept": c["intent_accept"], "steps": c["steps"], "learn": c["learn"], "load_model": load}
