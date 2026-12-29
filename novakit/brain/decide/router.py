"""The quick router: one fast, small-output model call for a request the road decider called quick
(novakit/brain/decide/road.py). It names the steps, or leaves the request to the model.

  act    the request is a quick action: run the steps it names now (the app skills' named actions, or a click,
         key or typing on a visible control) through the same safety-checked path the model's act tool uses
  model  anything else: the normal model plans it (looking, several steps, answers, writing, conversation)
  think  a hard question: the normal flow, on the smart model (smart_model.model) for this request

It sees only the request, the front app, the front window's labeled controls (already grabbed for the turn) and
the named actions of the app skills that cover that app or site (novakit/hands/app_tips.py), so it is quick.
When unsure it says model: a wrong quick action is worse than a slower right one. It never acts to send,
delete, buy or post; those always go to the model and its confirmations."""
from __future__ import annotations

import json
import re
import time

from novakit.brain.decide.decide import quiet_thinking

TIMEOUT_S = 3.0
MAX_STEPS = 6
MAX_VIEW_CHARS = 3500
GENERIC_DO = {"click", "double_click", "type", "key", "scroll", "wait", "menu_pick"}

SYSTEM = """You route one spoken request on a Mac. Pick exactly one road and answer with JSON only.

act: the WHOLE request is done right away by at most 4 steps from the named actions below and/or clicks, keys
  or typing on controls visible in the window view (ids like e12 or w5). No reading, judging or answering needed.
  {"route": "act", "steps": [...], "say": "two to five words, past tense"}
  step forms: {"action": "<name>"} or {"action": "<name>", "text": "..."} for a named action that takes text;
  {"do": "click", "id": "e12"}; {"do": "type", "text": "..."}; {"do": "key", "keys": "cmd+b"};
  {"do": "menu_pick", "path": "Format > Font > Bold"} for a menu bar command.
model: anything else: several steps, finding or reading something, writing, answering a question, chatting,
  anything about earlier conversation ("it", "that"), sending, deleting, buying or posting, or when unsure.
  {"route": "model"}
think: a hard question that needs careful reasoning, planning, maths or a weighed decision. {"route": "think"}"""


def view_text(app: str, view: str, actions: list[dict]) -> str:
    """What the router reads besides the request: front app, named actions, window view (cut to MAX_VIEW_CHARS). The
    local decider reads the same text into its cache before the request comes (local.py)."""
    rows = [f"- {a.get('name')}: {a.get('when')}" + (" (takes text)" if a.get("takes_text") else "")
            for a in actions or [] if isinstance(a, dict)]
    return (f"Front app: {app or 'unknown'}\n"
            + ("Named actions:\n" + "\n".join(rows) + "\n" if rows else "No named actions here.\n")
            + ("Window view:\n" + (view or "")[:MAX_VIEW_CHARS] + "\n" if view else "No window view.\n"))


def parse(raw: str) -> dict:
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        obj = json.loads(m.group(0)) if m else {}
    except ValueError:
        obj = {}
    return obj if isinstance(obj, dict) else {}


def expand(steps, actions: list[dict]) -> list[dict] | None:
    """The router's steps as act steps, or None when any step is unknown (then the model handles the request)."""
    if not isinstance(steps, list) or not 0 < len(steps) <= MAX_STEPS:
        return None
    by_name = {a["name"]: a for a in actions}
    out: list[dict] = []
    for s in steps:
        if not isinstance(s, dict):
            return None
        if "action" in s:
            a = by_name.get(str(s["action"]))
            if a is None:
                return None
            text = str(s.get("text") or "")
            if a.get("takes_text") and not text:
                return None
            for st in a["steps"]:
                out.append({k: v.replace("{text}", text) if isinstance(v, str) else v for k, v in st.items()})
        elif s.get("do") in GENERIC_DO:
            out.append({k: v for k, v in s.items() if k in ("do", "id", "text", "keys", "dx", "dy", "ms", "submit", "path")})
        else:
            return None
    return out


class Router:
    def __init__(self, client_fn, model_fn, vendor_fn=lambda: "anthropic", log=None, timeout_s: float = TIMEOUT_S):
        self.client_fn, self.model_fn, self.vendor_fn = client_fn, model_fn, vendor_fn
        self.log, self.timeout_s = log, timeout_s

    def route(self, text: str, app: str, view: str, actions: list[dict]) -> dict:
        """{"route": "act", "steps": [...], "say": str} | {"route": "model"} | {"route": "think"}; "ms" added."""
        t0 = time.perf_counter()
        model = self.model_fn()
        extra = quiet_thinking(model) if (self.vendor_fn() or "anthropic") == "anthropic" else {}
        try:
            r = self.client_fn().messages.create(
                model=model, max_tokens=400, system=SYSTEM, timeout=self.timeout_s,
                messages=[{"role": "user", "content": f"Request: {text}\n" + view_text(app, view, actions)}], **extra)
            obj = parse("".join(getattr(b, "text", "") or "" for b in r.content))
        except Exception as e:
            if self.log:
                self.log(f"  (router: {type(e).__name__}; the model takes it)")
            obj = {}
        ms = (time.perf_counter() - t0) * 1000
        road = obj.get("route")
        if road == "act":
            steps = expand(obj.get("steps"), actions)
            if steps:
                say = " ".join(str(obj.get("say") or "Done").split()[:8])
                return {"route": "act", "steps": steps, "say": say, "ms": ms}
        if road == "think":
            return {"route": "think", "ms": ms}
        return {"route": "model", "ms": ms}
