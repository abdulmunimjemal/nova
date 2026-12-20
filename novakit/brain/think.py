"""think_hard: a hard question goes to the smart model (smart_model.model, a stronger model than the fast one that
talks), with the context the fast model gives it. Speech stays on the fast model; this is for the few questions
that need more thinking (reasoning, planning, maths, a careful decision)."""
from __future__ import annotations

import re

SMART_MODEL = "claude-opus-5-5"

THINK_TOOL = {
    "name": "think_hard",
    "description": (
        "Hand a hard question to the smart model: tricky reasoning, planning, maths, careful writing, a decision "
        "with trade-offs, or anything you are not sure you can answer well quickly. Give the question and all the "
        "context it needs (it does not see the conversation). Say a short 'let me think about that' first. "
        "Never for speech you could not make sense of, small talk, or asking the user to repeat: say that yourself "
        "in one short line."),
    "input_schema": {"type": "object", "properties": {
        "question": {"type": "string"}, "context": {"type": "string"}}, "required": ["question"]},
}

THINK_SYSTEM = ("You are the careful thinker behind a voice assistant. Think it through, then answer clearly and "
                "briefly: the answer first, then the key reasons. Plain sentences that read well aloud; no tables.")


def validate(key: str, value) -> tuple[object, str | None]:
    s = str(value or "").strip()
    if not s or len(s) > 120 or any(c.isspace() for c in s):
        return None, "smart_model.model must be one model name."
    return s, None


def model_for(brain, name: str) -> str:
    """A model name for the current provider: a Claude name becomes OpenRouter's name on OpenRouter."""
    vendor = str(getattr(getattr(brain, "keys", None), "vendor", "") or "anthropic")
    if vendor == "openrouter":
        m = re.fullmatch(r"(claude-[a-z]+)-(\d+)-(\d+)", name.strip())
        if m:
            return f"anthropic/{m.group(1)}-{m.group(2)}.{m.group(3)}"
    return name


def smart_model(brain) -> str:
    try:
        cfg = brain.settings.get()
    except Exception:
        cfg = {}
    return model_for(brain, str((cfg.get("smart_model") or {}).get("model") or SMART_MODEL))


def stronger_model(brain) -> str:
    """The smart model when a request can move to it: the provider has it and it is not the one already talking."""
    vendor = str(getattr(getattr(brain, "keys", None), "vendor", "") or "anthropic")
    name = smart_model(brain)
    if name.startswith("claude-") and vendor != "anthropic":      # the default name: this provider does not have it
        return ""
    return "" if name == brain.model_in_use() else name


def think_hard(brain, inp: dict) -> str:
    q = str((inp or {}).get("question") or "").strip()
    if not q:
        return "Give the question."
    ctx = str((inp or {}).get("context") or "").strip()
    model = smart_model(brain)
    try:
        r = brain.keys.client.messages.create(
            model=model, max_tokens=2500, system=THINK_SYSTEM, timeout=120,
            messages=[{"role": "user", "content": (f"Context:\n{ctx}\n\n" if ctx else "") + f"Question: {q}"}])
    except Exception as e:
        return f"The smart model could not answer ({type(e).__name__}); answer as well as you can yourself."
    text = "".join(getattr(b, "text", "") or "" for b in r.content).strip()
    return f"The smart model ({model}) says:\n{text}" if text else "The smart model gave no answer."
