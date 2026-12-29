"""Describing a recorded step: what a tool call or a computer action did, in words and in timing, without the private text."""
from __future__ import annotations

import json
from dataclasses import dataclass, field


CLOCKS = ("observation", "transport", "inference", "dispatch", "app_response", "feedback")
CLOCK_NAMES = {"observation": "See", "transport": "Send", "inference": "Think", "dispatch": "Act",
               "app_response": "App", "feedback": "Check"}


def ms(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round((b - a) * 1000.0, 1)


@dataclass
class ActionTiming:
    """Monotonic marks (seconds, time.perf_counter) for one action. Derived ms via clocks()."""
    turn: int
    index: int
    command: str
    frame_t: float | None = None
    request_t: float | None = None
    headers_t: float | None = None
    line_start_t: float | None = None
    line_done_t: float | None = None
    dispatched_t: float | None = None
    app_response_t: float | None = None
    feedback_t: float | None = None
    tools_done_t: float | None = None       # the round before this request: its last tool finished
    reply_done_t: float | None = None       # the round before this request: the model's reply fully written
    waited_ms: float | None = None          # time spent waiting for the user (an approval)
    extra: dict = field(default_factory=dict)

    def clocks(self) -> dict[str, float | None]:
        headers = self.headers_t if self.headers_t is not None else self.request_t
        return {
            "observation": ms(self.frame_t, self.request_t),
            "transport": ms(self.request_t, self.headers_t),
            "inference": ms(headers, self.line_start_t),
            "dispatch": ms(self.line_done_t, self.dispatched_t),
            "app_response": ms(self.dispatched_t, self.app_response_t),
            "feedback": ms(self.app_response_t, self.feedback_t),
            "line": ms(self.line_start_t, self.line_done_t),
            "view_tools": ms(self.frame_t, self.tools_done_t),
            "view_reply": ms(self.frame_t, self.reply_done_t),
            "round_prep": ms(self.tools_done_t, self.request_t),
            "total": ms(self.frame_t if self.frame_t is not None else self.request_t,
                        self.app_response_t if self.app_response_t is not None else self.dispatched_t),
        }


def timing_table(rows: list[dict]) -> str:
    """Freefall's timing table. rows: dicts with turn, index, command and a clocks dict."""
    cols = ["observation", "transport", "inference", "line", "dispatch", "app_response", "feedback", "total"]
    short = ["obs", "net", "inf", "line", "disp", "app", "fb", "total"]
    head = f"{'#':>5}  {'command':<34}" + "".join(f"{s:>7}" for s in short)
    out = [head, "-" * len(head)]
    for t in rows:
        c = t.get("clocks") or {}
        cells = "".join(f"{'-' if c.get(k) is None else format(c[k], '.0f'):>7}" for k in cols)
        cmd = str(t.get("command") or "")
        cmd = cmd if len(cmd) <= 34 else cmd[:31] + "..."
        out.append(f"{t.get('turn', 0)}.{t.get('index', 0):<3}  {cmd:<34}{cells}")
    return "\n".join(out)


# ------------------------------------------------------------------ describing steps in plain words
def clip(s, n=40) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "..."


def describe_step(step: dict, keep_text: bool = False) -> str:
    """One act step in plain words, e.g. 'Click e12', 'Type 14 characters into e5', 'Press cmd+s'."""
    if not isinstance(step, dict):
        return "Unknown step"
    do = str(step.get("do") or step.get("action") or "").lower()
    target = str(step.get("id") or "")
    on = f" {target}" if target else ""
    text = step.get("text")
    if do in ("click", "press"):
        return f"Click{on}" if target else "Click"
    if do in ("double_click", "right_click", "triple_click", "middle_click", "hover"):
        return do.replace("_", " ").capitalize() + on
    if do == "click_xy":
        return f"Click at {step.get('x')},{step.get('y')}"
    if do in TYPING_STEPS:
        what = f'"{clip(text, 30)}"' if keep_text else f"{len(str(text or ''))} characters"
        return f"Type {what}" + (f" into {target}" if target else "")
    if do in ("key", "keys", "hotkey"):
        return f"Press {clip(step.get('keys') or step.get('key') or text, 24)}"
    if do == "scroll":
        return f"Scroll {step.get('direction') or step.get('dir') or ''}{on}".strip()
    if do == "drag":
        return f"Drag{on}" + (f" to {step.get('to')}" if step.get("to") else "")
    if do == "wait":
        return f"Wait {step.get('seconds') or 0.5} s"
    if do in ("open", "open_app"):
        return f"Open {clip(step.get('app') or text or target, 30)}"
    return (do or "step").replace("_", " ").capitalize() + on


TYPING_STEPS = ("type", "insert", "set", "fill", "write")


def redact_input(name: str, inp: dict, keep_text: bool) -> dict:
    """What is stored for a tool call: typed text only as its length unless kept on purpose."""
    try:
        out = json.loads(json.dumps(inp, default=str))
    except (TypeError, ValueError):
        return {}
    if keep_text or not isinstance(out, dict):
        return out if isinstance(out, dict) else {}
    steps = out.get("steps")
    if isinstance(steps, list):
        for st in steps:
            if isinstance(st, dict) and isinstance(st.get("text"), str) and \
                    str(st.get("do") or "").lower() in TYPING_STEPS:
                st["text"] = f"[{len(st['text'])} characters]"
    if name != "see":
        for k in ("body", "text", "content"):
            if isinstance(out.get(k), str) and out[k]:
                out[k] = f"[{len(out[k])} characters]"
    return out


def describe_tool(name: str, inp: dict, keep_text: bool = False) -> list[str]:
    """Rows for the live step list: one per act step, else one for the tool."""
    inp = inp if isinstance(inp, dict) else {}
    if name == "act":
        steps = inp.get("steps") or []
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except ValueError:
                steps = []
        rows = [describe_step(s, keep_text) for s in steps if isinstance(s, dict)]
        return rows or ["Act"]
    if name == "see":
        app = inp.get("app") or "the front app"
        return [f"Find \"{clip(inp['find'], 24)}\" in {app}" if inp.get("find") else f"Read {app}"]
    if name == "look":
        return ["Look at the screen"]
    if name == "open_app":
        return [f"Open {clip(inp.get('app') or inp.get('name'), 30)}"]
    if name == "open_url":
        return [f"Open {clip(inp.get('url'), 34)}"]
    if name == "guide":
        return ["Show you how"]
    if name == "hover":
        return [f"Hover over {inp['id']}" if inp.get("id") else f"Hover at {_xy(inp)}"]
    if name == "inspect":
        return [f"Zoom in at {_xy(inp)}"]
    if name == "copy_region":
        return [f"Copy a picture of the screen at {_xy(inp)}"]
    if name == "point":
        return [f"Point: {clip(inp.get('instruction'), 30)}"]
    return [name.replace("_", " ").capitalize()]


def _xy(inp: dict) -> str:
    try:
        return f"{int(float(inp['x']))}, {int(float(inp['y']))}"
    except (KeyError, TypeError, ValueError):
        return "a spot"


def outcome_of(output) -> str:
    """done, failed or waiting, from a tool's result text."""
    if not isinstance(output, str):
        return "done"
    head = output.split("Now:")[0]
    low = head.lower()
    if low.startswith("needs a spoken yes") or "needs approval" in low:
        return "waiting"
    if low.startswith(("stopped", "refused", "error", "dry run: not done")) or "check failed" in low or \
            "could not" in low or "is not running" in low or "unknown step" in low:
        return "failed"
    return "done"
