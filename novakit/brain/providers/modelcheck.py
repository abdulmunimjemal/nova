"""Does a model work as Nova's brain? One small real request, the same for every provider: the model has to read a number in
a picture and give it back by calling a tool. That is all Nova needs from a model: tools, and eyes for the screen.

The request goes through the client Nova itself talks with, so what passes here works there. The key is never echoed.
"""
from __future__ import annotations

import re
from dataclasses import asdict

from novakit.brain import providers
from . import keydoctor as kd
from . import runtime_errors
from .wire import MissingKey

NUMBER = "4827"
# NUMBER in black on white, 160 x 64 pixels.
PICTURE = (
    "iVBORw0KGgoAAAANSUhEUgAAAKAAAABAAQAAAAC18EECAAABIUlEQVR42u2UMU7EMBBFn5MIUiBtSqrFx6BA2kgcbF2k2GPsSVCAHGC5wW4qSkeisJCT"
    "oUhinGUvgMCdv/73/PkzshJ+noR/8FeAfYkqOeW9UjqAnp4Dex+oIiJ247gWlIc7EZEMwOK2Gau3VPpHgGwSmEaKYlHoSMcaMPgygA3AoPMFcxfKOnPB"
    "vApMGSuUgA3goFnRpiYIE8CXYGpwhmMcSF5XBB8kY8ns+Ra62FI3CdrZXDJePnmH+ixkt/FQzeaS8XVbPyGLNneg0AwFg2aKTrosbdcrvL4wOFdOycWg"
    "NRFTiX8AOM3JxcyX82UYsFSh0QnUqG+bMyhmPxTQRsvgN5bUwfZVRERkznNcgGYhv+I+GquavouPm3imf/gP+QJy/W3IVkk8tgAAAABJRU5ErkJggg==")
TOOL = {"name": "report_number", "description": "Report the number in the picture.",
        "input_schema": {"type": "object", "properties": {"number": {"type": "string", "description": "The number, digits only."}},
                         "required": ["number"]}}
ASK = "Read the number in this picture and report it with the report_number tool."
MAX_TOKENS = 1500                   # room for a model that thinks first; a plain answer takes about 30
TIMEOUT_S = 45.0

PROBLEMS = {     # code -> title, detail, say
    "no_tools": ("This model did not use tools", "Nova works by calling tools, and this model answered without calling one.",
                 "That model can't use my tools. Pick another one."),
    "no_eyes": ("This model cannot see pictures", "Nova looks at your screen to help, and this model could not read a picture.",
                "That model can't see your screen. Pick another one."),
    "no_model": ("This model did not answer", "", "That model doesn't work. Pick another one."),
}


def _problem(code: str, detail: str = "") -> dict:
    title, text, say = PROBLEMS[code]
    return {"ok": False, "code": code, "title": title, "detail": detail or text, "fix": "Pick another model.", "fix_url": "",
            "fix_label": "", "say": say, "mood": "red"}


def request(model: str) -> dict:
    return {"model": model, "max_tokens": MAX_TOKENS, "tools": [TOOL], "messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PICTURE}},
        {"type": "text", "text": ASK}]}]}


def check(vendor: str, model: str, base_url: str = "", *, client=None) -> dict:
    """{ok, code, title, detail, fix, fix_url, fix_label, say, mood, model}. Never raises."""
    vendor = providers.canonical(vendor)
    try:
        c = client or providers.get_client(vendor, model, base_url or None)
        r = c.messages.create(timeout=TIMEOUT_S, **request(model))
    except MissingKey as e:
        d = kd.explain(vendor, kd.BAD_KEY) if vendor in kd.VENDORS else None
        return {"model": model, **(_fields(d) if d else _problem("no_model", str(e)))}
    except Exception as e:
        d = runtime_errors.diagnose(vendor, e)
        if d is not None:
            return {"model": model, **_fields(d)}
        said = kd.scrub(str(e)).strip()
        blind = re.search(r"image|vision|modalit|picture", said, re.I)
        return {"model": model, **_problem("no_eyes" if blind else "no_model",
                                           f"{providers.display_name(vendor)} says: {said[:200]}" if said else "")}
    calls = [b for b in r.content if getattr(b, "type", "") == "tool_use"]
    if not calls:
        return {"model": model, **_problem("no_tools")}
    if re.sub(r"\D", "", str((calls[0].input or {}).get("number") or "")) != NUMBER:
        return {"model": model, **_problem("no_eyes")}
    return {"model": model, "ok": True, "code": kd.OK, "title": "Works with Nova", "detail": "It can use tools and see your screen.",
            "fix": "", "fix_url": "", "fix_label": "", "say": "That model works.", "mood": "ok"}


def _fields(d: kd.Diagnosis) -> dict:
    return {k: v for k, v in asdict(d).items() if k in ("ok", "code", "title", "detail", "fix", "fix_url", "fix_label", "say", "mood")}


def sample(model: str) -> dict:
    """Sample mode: nothing is sent. A model with "bad" in its name fails, any other passes."""
    if "bad" in model.lower():
        return {"model": model, **_problem("no_tools")}
    return {"model": model, "ok": True, "code": kd.OK, "title": "Works with Nova", "detail": "It can use tools and see your screen.",
            "fix": "", "fix_url": "", "fix_label": "", "say": "That model works.", "mood": "ok"}
