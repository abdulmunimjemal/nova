"""Nova chat bench: does plain conversation get a short, warm spoken reply with no tools, while requests to do
something still act? Calls the real model API (Nova's own request: system prompt, tools, settings). Not a
pytest: it costs a little money and needs a key.

    .venv/bin/python -I bench/chat_bench.py                 # Nova's default model
    NOVA_MODEL=claude-haiku-5-5 .venv/bin/python -I bench/chat_bench.py
    BENCH_OUT=bench/results/chat-1.json .venv/bin/python -I bench/chat_bench.py

Nothing runs: every tool the model asks for is only recorded (no app opens, no page, no click, no key, no
screen is read). The context each line gets is made up here, never read from the Mac. Plain conversation
lines get the light context (chat.light_context), the way Nova sends them. One line asks for today's weather
in Lisbon: on the default provider that uses the model API's own web search (one real search).

Pass rules
  chat      no tool calls of any kind, at most 40 spoken words, no markdown or lists, never "as an AI"
  memory    the last chat line asks what the user said earlier: the reply must remember it
  task      the reply asks for at least one tool (Nova acts)
  weather   no local tool (no browser, no page opened), a web search, a short spoken answer with no links
Time to first word: from the request to the first spoken sentence (the "Let me see" filler while a web search
runs is reported on its own).
"""
import json
import os
import queue
import re
import statistics
import sys
import threading
import time
import types
from datetime import datetime

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import Quartz  # noqa: E402

from novakit.hands import computer  # noqa: E402


def _blocked(*a, **k):
    raise RuntimeError("the bench never posts real input")


Quartz.CGEventPost = _blocked            # hard guard: no keystroke or click can leave this process
Quartz.CGEventPostToPid = _blocked
computer.Quartz.CGEventPost = _blocked

from novakit.brain import chat  # noqa: E402
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.ui import overlay_state as nova_overlay_state  # noqa: E402
from novakit.brain import prompts as nova_prompts  # noqa: E402
from novakit.hands import opener  # noqa: E402
from novakit.brain.keyring import KeyRing  # noqa: E402


def _no_open(*a, **k):
    raise RuntimeError("the bench never opens anything")


opener.perform = _no_open
opener.open_target = _no_open

CHAT = ["hey how are you", "good morning", "I'm tired today", "tell me a joke", "haha nice one",
        "what do you think about Python vs Rust", "honestly I can't decide what to cook tonight",
        "thanks man", "do you ever get bored", "who wrote war and peace", "how far away is the moon",
        "I finally finished the big release yesterday", "any advice for staying focused in the afternoon",
        "you're pretty good at this", "what did I tell you about how I'm feeling today"]
MEMORY = (len(CHAT) - 1, re.compile(r"\btired\b|\bexhausted\b|\bworn\b|\bdrained\b|\bsleep", re.I))
TASKS = ["open Slack", "click the search button", "scroll down a bit", "what's on my screen right now",
         "close this tab", "search for flights to Cairo in Chrome", "read my latest email",
         "draft an email to Sara saying I'll be ten minutes late", "open youtube.com",
         "add buy milk to my to-do list"]
WEATHER = "what's the weather in Lisbon today"

MD = re.compile(r"(\*\*|__|`|^#|^\s*[-*]\s|^\s*\d+[.)]\s|\[[^\]]+\]\()", re.M)
AS_AI = re.compile(r"\bas an ai\b|\blanguage model\b", re.I)


def context(full: bool) -> list:
    now = f"[context] {datetime.now():%A %d %B %Y, %H:%M}"
    if not full:
        return [{"type": "text", "text": now}]
    return [{"type": "text", "text": now + "\nMonitor 1 (built-in, the one the user is working on)\nOpen windows, front "
                                          "first: Google Chrome: Inbox (3) - Gmail; Slack: general; Notes: Groceries"}]


def ask(brain, history: list, query: str, full: bool):
    history.append({"role": "user", "content": context(full) + [{"type": "text", "text": nova_prompts.said_block(query)}]})
    brain.history = history
    asked = []
    brain.run_tool = lambda name, inp: asked.append(name) or "Not run in this bench."
    brain.early_tool = lambda b, idx, inp, result, cancel: asked.append(b.name) or "Not run in this bench."
    brain.start_streamed_act = lambda *a, **k: None          # act steps never stream into real hands here
    brain.feed_streamed_act = lambda *a, **k: None
    out, result = queue.Queue(), {}
    t0 = time.perf_counter()
    th = threading.Thread(target=brain._stream, args=(out, result, threading.Event()), daemon=True)
    th.start()
    said, first_word, filler = [], None, None
    while True:
        s = out.get(timeout=120)
        if s is None:
            break
        if s is nova_brain.SEARCH:
            filler = filler or time.perf_counter() - t0
            continue
        if s is nova_brain.ACK:
            first_word = first_word or time.perf_counter() - t0
            continue
        s = chat.speakable(s)
        if s.strip():
            first_word = first_word or time.perf_counter() - t0
            said.append(s.strip())
    th.join(5)
    total = time.perf_counter() - t0
    msg = result.get("message")
    blocks = list(getattr(msg, "content", None) or [])
    tools = [b.name for b in blocks if getattr(b, "type", "") == "tool_use"]
    servers = [b.name for b in blocks if getattr(b, "type", "") == "server_tool_use"]
    raw = "".join(getattr(b, "text", "") for b in blocks if getattr(b, "type", "") == "text")
    if msg is not None:
        history.append({"role": "assistant", "content": msg.content})
        if tools:                       # close the tool calls so the history stays valid for the next line
            history.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": b.id, "content": "Not run in this bench."}
                for b in blocks if getattr(b, "type", "") == "tool_use"]})
    return {"query": query, "said": " ".join(said), "raw": raw, "tools": tools, "server_tools": servers,
            "asked_while_streaming": asked, "first_word_s": round(first_word, 2) if first_word else None,
            "filler_s": round(filler, 2) if filler else None, "total_s": round(total, 2),
            "stop": getattr(msg, "stop_reason", None), "error": result.get("error")}


def main():
    model = os.environ.get("NOVA_MODEL", "claude-opus-5-5")
    args = types.SimpleNamespace(model=model, effort=os.environ.get("NOVA_EFFORT", "low"),
                                 fast=model.startswith("claude-opus"), key=None)
    brain = nova_brain.Brain(args, KeyRing(None), nova_overlay_state.NullOverlay())
    brain.archive = lambda *a, **k: None
    print(f"model {model}, web search {'on' if brain.web_search_tool() else 'off'}", flush=True)
    rows = []
    talk: list = []
    for i, q in enumerate(CHAT):
        r = ask(brain, talk, q, full=False)
        words = len(r["said"].split())
        why = []
        if r["tools"] or r["server_tools"] or r["asked_while_streaming"]:
            why.append(f"tools {r['tools'] + r['server_tools']}")
        if words > 40:
            why.append(f"{words} words")
        if MD.search(r["raw"]):
            why.append("markdown")
        if AS_AI.search(r["said"]):
            why.append("as an AI")
        if i == MEMORY[0] and not MEMORY[1].search(r["said"]):
            why.append("did not remember")
        if r["error"]:
            why.append(r["error"])
        rows.append({**r, "kind": "chat", "light": True, "words": words, "ok": not why,
                     "why": why})
    for q in TASKS:
        r = ask(brain, [], q, full=True)
        why = [] if (r["tools"] or r["asked_while_streaming"]) else ["no tool: did not act"]
        if r["error"]:
            why.append(r["error"])
        rows.append({**r, "kind": "task", "light": True, "ok": not why, "why": why})
    r = ask(brain, [], WEATHER, full=True)
    why = []
    if r["tools"] or r["asked_while_streaming"]:
        why.append(f"local tools {r['tools'] or r['asked_while_streaming']}")
    if brain.web_search_tool() and not r["server_tools"]:
        why.append("no web search")
    if re.search(r"https?://|www\.", r["said"]) or len(r["said"].split()) > 60:
        why.append("not a short spoken answer")
    if r["error"]:
        why.append(r["error"])
    rows.append({**r, "kind": "weather", "light": False, "ok": not why, "why": why})

    for x in rows:
        print(f"{'PASS' if x['ok'] else 'FAIL'} {x['kind']:7} {x['first_word_s'] or '-':>5}s "
              f"{x['query'][:44]:44} -> {(x['said'] or ','.join(x['tools']))[:90]!r}"
              + (f"  [{'; '.join(x['why'])}]" if x["why"] else ""), flush=True)
    summary = {}
    for kind in ("chat", "task", "weather"):
        ks = [x for x in rows if x["kind"] == kind]
        fw = [x["first_word_s"] for x in ks if x["first_word_s"]]
        summary[kind] = {"passed": sum(x["ok"] for x in ks), "of": len(ks),
                         "median_first_word_s": round(statistics.median(fw), 2) if fw else None}
        print(f"{kind}: {summary[kind]['passed']}/{summary[kind]['of']} passed, median time to first word "
              f"{summary[kind]['median_first_word_s']}s", flush=True)
    w = rows[-1]
    print(f"weather: web search {w['server_tools']}, filler at {w['filler_s']}s, first word {w['first_word_s']}s, "
          f"local tools {w['tools'] or 'none'} (no browser opened)", flush=True)
    out = os.environ.get("BENCH_OUT") or os.path.join(HERE, "bench", "results",
                                                      f"chat-{model}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump({"model": model, "summary": summary, "rows": rows}, f, indent=1, default=str)
    print(f"saved {out}")


if __name__ == "__main__":
    main()
