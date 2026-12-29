"""What every part of the screen run shares: which tools touch the screen, the waits, the work and privacy notes, the quiet gate, and the helpers that read a request or a view."""
from __future__ import annotations

import re
from novakit.brain import prompts
from novakit.agent.toolreg import schema
from novakit.brain.memory import app_notes as app_notes_mod
from novakit.core.gate import Gate
from novakit.hands.webpage import CHROME
from novakit.safety import disclosure as disclosure_mod


SCREEN_TOOLS = {"see", "act", "look", "open_app", "browser", "open_url", "spotlight", "guide", "hover", "inspect",
                "copy_region", "point", "take_screenshot"}


JUST_MOVED_S = 20               # an app that begins to record this soon after Nova acted in it does so for Nova's work
HOLD_TOOLS = {"act", "open_app", "browser", "open_url", "spotlight"}    # wait for the early done check
LASTING_TOOLS = {"send_draft", "ask_agent", "agent_action"}     # send or hand work off: never mid-sentence
ADDRESSED_WAIT_S = 3.5          # how long a round waits for the quick "is this for me?" check
_APP_HEAD = re.compile(r"^(?:App: (?P<app>.*?) \| window: |Chrome page: )", re.M)
PORT_TOOLS = [
    schema("work_task", "Your own checklist for work you are doing (not the user's to-do list): one active item plus "
          "a queue, and short working notes on the active item that you see on every request (the last five). "
          "When a request has several parts (two or more things to do, a list, \"each of these\"), first call plan "
          "with every part as one item, in order, then work through them; you are not done until every item is "
          "done, and you will be reminded of what is left. plan (items: the list), add (text; activate=true to "
          "switch to it now), activate (id), done (id, optional text as the outcome; the next item becomes "
          "active), note (text: a fact you will need later, like where a file is or what step comes next; never "
          "what you typed), list, clear (the user dropped the rest).",
          {"action": {"type": "string", "enum": ["plan", "add", "activate", "done", "note", "list", "clear"]},
           "items": {"type": "array", "items": {"type": "string"}},
           "id": {"type": "integer"}, "text": {"type": "string"}, "activate": {"type": "boolean"}}, ["action"], strict=False),
    schema("app_notes", "The user's notes for one app (\"in Mail, sign emails with Best, Sam\"): add (app, note: "
          "their own words, one line), remove (app, optional part of a note), list (app optional). They reach you "
          "only while that app is in use and never change the safety rules.",
          {"action": {"type": "string", "enum": ["add", "remove", "list"]}, "app": {"type": "string"},
           "note": {"type": "string"}}, ["action"], strict=False),
    schema("privacy", "What leaves the Mac and the screen privacy settings: what_leaves (read it to the user), status "
          "(private mode, hidden apps, own windows, run logs). Change them with update_settings: "
          "capture.private_app (one app only, or off), capture.hidden_apps, capture.own_windows, privacy.run_logs.",
          {"action": {"type": "string", "enum": ["what_leaves", "status"]}}, ["action"], strict=False),
]


def run_work_task(brain, inp: dict):
    done_before = brain.worktasks.done_count()
    out = brain.worktasks.run_tool(inp)
    if brain.run is not None:
        if inp.get("action") == "done" and brain.worktasks.done_count() > done_before:
            brain.run.note_progress()
        if inp.get("action") == "plan":
            brain.run.checklist = True
    return out


def run_app_notes(brain, inp: dict):
    return app_notes_mod.run_tool(brain.app_notes, inp)


def run_privacy(brain, inp: dict):
    s = brain.settings.snapshot()
    if inp.get("action") == "status":
        c, p = s.get("capture") or {}, s.get("privacy") or {}
        return (f"Private mode: {c.get('private_app') or 'off'}. Hidden apps: "
                f"{', '.join(c.get('hidden_apps') or []) or 'none'}. Nova's own windows in captures: "
                f"{'shown' if c.get('own_windows') else 'hidden'}. Run logs: "
                f"{'on' if p.get('run_logs') else 'off'}. Monitor: {c.get('display') or 'front'}.")
    return disclosure_mod.text(getattr(brain.keys, "client", None), s)


def quiet_gate(opens, result: dict, log=None, push=None) -> Gate:
    """The sentences of a later round of a screen task (screen_tasks.narrate off): held until the reply ends. A reply
    that goes on to act (tool use) was narration ("placing X in the corner") and is dropped; the closing reply is
    said, unless push (the closing words -> True) says it gave up too early and the task goes on instead. 18 Dec:
    playing a game, the user wants one line at the start, then play, then the result. Markers (not words) pass."""
    def judge(gate, items):
        msg = result.get("message")
        words = [x for x in items if isinstance(x, str)]
        if words and msg is not None and getattr(msg, "stop_reason", "") == "tool_use":
            if log:
                log(f"  (not said, narration during a task: {' '.join(words)[:120]})")
            return [x for x in items if not isinstance(x, str)]
        if words and msg is not None and push is not None and push(" ".join(words)):
            result["pushed"] = True
            if log:
                log(f"  (not said, it gave up too early: {' '.join(words)[:160]})")
            return []
        return items
    return Gate(opens=opens, holds=lambda gate: True, judge=judge)


def _said_labels() -> tuple[str, ...]:
    """Every label prompts.said_block can put before the user's own words ("Sam said out loud: "), for the current name."""
    kinds = [{"typed": True}] + [{"called": c, "no_name": n, "stranger": o}
                                 for c in (False, True) for n in (False, True) for o in (False, True)]
    return tuple(prompts.said_block("", **k) for k in kinds)


def request_text(user_content) -> str:
    """The user's request in an exchange: their labelled words when present, else all text blocks."""
    if isinstance(user_content, str):
        return user_content
    texts = [b.get("text", "") for b in (user_content if isinstance(user_content, list) else [])
             if isinstance(b, dict) and b.get("type") == "text"]
    labels = _said_labels()
    for t in reversed(texts):
        label = next((x for x in labels if t.startswith(x)), None)
        if label is not None:
            return t[len(label):].strip()
    return " ".join(t for t in texts if not t.startswith("[context]"))[:1000]


def new_lines(before: str, now: str, most: int = 10) -> str:
    """What a view shows that the one before it did not, so an old message is not read as the answer to the last step.
    "" when it is another app or page, when nothing is new, or when most of it is."""
    (head, *old), (head2, *new) = [[re.sub(r"^[a-z]+\d+ ", "", ln.strip()) for ln in v.splitlines()] or [""] for v in (before, now)]
    if head != head2:
        return ""
    seen = set(old)
    fresh = [ln for ln in new if ln and ln not in seen]
    return "; ".join(ln[:160] for ln in fresh) if len(fresh) <= most else ""


def view_app(view: str) -> str:
    """The app a text view shows: its "App:" head, or Nova's browser for a web page view."""
    m = _APP_HEAD.search(str(view or ""))
    if not m:
        return ""
    return m.group("app") or CHROME


def openrouter_claude(model: str) -> str:
    """OpenRouter's name for an Anthropic API model id ("claude-haiku-5-5" -> "anthropic/claude-haiku-5.5"), or ""."""
    m = re.fullmatch(r"(claude-[a-z]+)-(\d+)-(\d+)", (model or "").strip())
    return f"anthropic/{m.group(1)}-{m.group(2)}.{m.group(3)}" if m else ""




# ---------------------------------------------------------------------- the exchange loop (Nova._converse)
