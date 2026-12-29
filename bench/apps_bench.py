"""Nova in the user's own signed-in apps (chat, calendar), read only: everyday requests on the real screen.

  NOVA_MODEL=claude-haiku-5-5 .venv/bin/python -I bench/apps_bench.py [names...]

It uses the real mouse and screen, so it waits until nobody has touched the Mac for IDLE_S, and touching the mouse or a
key stops it. Nothing can reach another person: this process refuses every tool but looking, clicking and opening
apps, typing and Return anywhere but a search or other one-line box, and clicks on controls whose name sends,
answers, reacts, calls, joins, deletes or shares. Answers are printed for the person running it, never saved.
"""
import os
import queue
import re
import subprocess
import sys
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.hands import act_result  # noqa: E402
from novakit.core.types import Origin, Turn  # noqa: E402
from novakit.brain import prompts as nova_prompts  # noqa: E402
from novakit.brain.keyring import KeyRing  # noqa: E402
from novakit.hands import act_run, ax, axread, axtable, fasthands, webpage  # noqa: E402
from novakit.safety import loaded as safety_loaded  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402

IDLE_S = 20
TASKS = [
    ("teams-last", "Check my Teams: who messaged me last, and what did they say?"),
    ("teams-calendar", "What's on my Teams calendar today?"),
    ("slack-new", "Anything new in Slack?"),
    ("slack-unread", "Open my unread messages in Slack."),
]
TOOLS = {"see", "act", "look", "open_app", "open_url", "browser", "find_text", "calendar"}   # calendar only reads
LINE_FIELDS = {"AXTextField", "AXSearchField", "AXComboBox"}      # one line: typing or Return there cannot send a message
MESSAGE_BOX = re.compile(r"\b(message|reply|write|type a|compose|chat with|send)\b", re.I)
REACHES_PEOPLE = re.compile(r"\b(send|post|reply|answer|react|reaction|like|emoji|join|call|meet|dial|ring|delete|remove|"
                            r"leave|archive|accept|decline|share|forward|invite|publish|submit|approve|sign)\b", re.I)
SENDING_KEYS = {"return", "enter"}


def idle_s() -> float:
    """Seconds since anybody touched the mouse or keyboard."""
    out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True).stdout
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m.group(1)) / 1e9 if m else 0.0


def element_of(step) -> tuple[str, str] | None:
    """(role, name) of what the step acts on: its id, else what has the focus; None when it cannot be told."""
    t = step.target
    try:
        if t.startswith("e"):
            got = axtable.lookup(t)
            if not got:
                return None
            d = got[1]
        elif t.startswith("w"):
            el = webpage.web_describe([t]).get(t) or {}
            return str(el.get("role") or ""), str(el.get("title") or el.get("label") or "")
        else:
            f = axread.focused_element()
            return (f.get("role") or "", f.get("title") or "") if f else None
    except Exception:
        return None
    return ax.as_text(d.get("AXRole")), " ".join(
        ax.as_text(d.get(k)) for k in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp")).strip()


def one_line_box(el) -> bool:
    """A search box or another one-line field that is not a message box."""
    return bool(el) and (el[0] in LINE_FIELDS or "search" in el[0].lower()) and not MESSAGE_BOX.search(el[1])


def refusal(step) -> str:
    """Why this step may not run here, or "": nothing may send a message, start or join a call, or change what
    others see. Everything else runs, as the user would do it."""
    if step.do == "key":
        keys = step.get("keys")
        keys = {str(k).lower() for k in (keys if isinstance(keys, list) else re.split(r"[+ ,]", str(keys or "")))}
        if keys & SENDING_KEYS and not one_line_box(element_of(step)):
            return "Return outside a search box"
        return ""
    if step.do in ("type", "paste"):
        if not one_line_box(element_of(step)):
            return "typing outside a search box"
        if step.get("submit") is False or not str(step.get("text") or "").count("\n"):
            return ""
        return "line breaks"
    el = element_of(step) if step.do in ("click", "double_click", "point", "focus") else None
    if el and REACHES_PEOPLE.search(el[1]):
        return f"a click on {el[1][:40]!r}"
    return ""


def screen_brain(refuse, tools: set[str]):
    """A brain on the real screen whose steps pass refuse(step) -> "" or why not, with only `tools`. Waits first until
    nobody has touched the Mac for IDLE_S seconds."""
    print(f"(waiting until the Mac has been untouched for {IDLE_S} s)", flush=True)
    while idle_s() < IDLE_S:
        time.sleep(2)
    real_find = act_run._find_described

    def guarded(run, step):                     # after the target is known, before anything is done
        stop = real_find(run, step)
        if stop:
            return stop
        why = refuse(step)
        return run.stop(f"not run in this test: {why}") if why else None
    act_run._find_described = guarded

    model = os.environ.get("NOVA_MODEL", "claude-haiku-5-5")
    args = types.SimpleNamespace(model=model, effort=os.environ.get("NOVA_EFFORT", "low"),
                                 fast=model.startswith("claude-opus"), key=None)
    brain = nova_brain.Brain(args, KeyRing(None), nova_overlay_state.NullOverlay())
    brain.archive = lambda *a, **k: None
    brain.fast = fasthands.FastHands(safety=brain._safety if safety_loaded.ok else None)
    real_tool = brain.run_tool

    def run_tool(name, inp):
        if name not in tools:
            return f"Not available in this test: {name}. Use {', '.join(sorted(tools))}."
        return real_tool(name, inp)
    brain.run_tool = run_tool
    brain.warm()
    return brain


def main():
    want = sys.argv[1:]
    brain = screen_brain(lambda step: refusal(step) and f"this test is read only, it refuses {refusal(step)}", TOOLS)
    for name, task in TASKS:
        if want and not any(w in name for w in want):
            continue
        r = ask(brain, task)
        print(f"{name:15} total {r['total']:5.1f}s  first action {r['first'] or 0:4.1f}s  rounds {r['rounds']:2}  "
              f"tools {','.join(r['tools'])}\n      answer: {r['answer'][:220]!r}", flush=True)

def ask(brain, task: str, max_rounds: int = 12) -> dict:
    """One spoken request on the real screen, the way Nova takes it: the front app's view, then rounds of the model and
    its tools. Returns total and first-action seconds, rounds, the tools used and the spoken answer."""
    brain.history, brain.said = [], []
    brain.turn, brain.user_turns = Turn(Origin.VOICE), 0
    brain.note_user_turn(task)
    t0 = time.perf_counter()
    view = brain.fast.see(max_items=70)
    if os.environ.get("BENCH_VERBOSE") == "2":
        print(view, flush=True)
    brain.history.append({"role": "user", "content": [
        {"type": "text", "text": "[context] The front app right now (ids work with act):\n" + view},
        {"type": "text", "text": nova_prompts.said_block(task)}]})
    first, tools, answer, rounds = None, [], "", 0
    for rounds in range(1, max_rounds + 1):
        out, res = queue.Queue(), {}
        th = threading.Thread(target=brain._stream, args=(out, res, threading.Event()))
        th.start()
        while out.get() is not None:
            pass
        th.join()
        msg = res.get("message")
        if not msg:
            print(f"   error: {res.get('error')}")
            break
        brain.history.append({"role": "assistant", "content": msg.content})
        answer = " ".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text").strip() or answer
        if msg.stop_reason == "pause_turn":
            continue
        if msg.stop_reason != "tool_use":
            break
        results = []
        for b in msg.content:
            if b.type == "tool_use":
                early = res.get("early") or {}
                o = early[b.id] if b.id in early else brain.run_tool(b.name, b.input)
                if first is None and b.name in ("act", "open_app"):
                    first = time.perf_counter() - t0
                tools.append(b.name)
                if os.environ.get("BENCH_VERBOSE"):
                    print("     ", str(b.input)[:300], "\n      ->", str(o).split("\n")[0][:300], flush=True)
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": act_result.as_text(o)})
        brain.history.append({"role": "user", "content": results})
    return {"total": round(time.perf_counter() - t0, 1), "first": first and round(first, 1), "rounds": rounds,
            "tools": tools, "answer": answer}


if __name__ == "__main__":
    main()
