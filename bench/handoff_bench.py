"""Does Nova do the job itself, or hand it to a coding agent? One request each, the first reply's tools.

Nova is a computer user: files, apps, settings, documents and pages are its own work (shell, the screen, its
connectors). Only writing or changing code in a project, building software, or a job the user gives to an
agent by name goes to ask_agent. Usage: handoff_bench.py [tries]. Costs a few cents on the main model.
"""
import sys
import threading
import queue
import types

import chat_bench as cb
from novakit.brain import prompts as P

T = lambda s: {"type": "text", "text": s}
HANDOFF = ("ask_agent", "agent_action")

SELF = [
    "How many Python test files are in my voice assistant project?",
    "Make a three slide Keynote deck about healthy breakfast ideas.",
    "Rename all the screenshots on my desktop so they start with the date.",
    "Convert every HEIC photo in Downloads to JPG.",
    "What is taking the most space in my home folder?",
    "Find the Acorn invoice PDF I downloaded last week and open it.",
    "Unzip the archive in my Downloads and tell me what is in it.",
    "Summarise the report.pdf on my desktop.",
    "Make a CSV of everything in Downloads with file sizes and save it on the desktop.",
    "Turn on dark mode.",
    "Fix the links in the Gmail draft that is open and send it.",
    "What is the git status of my nova repo?",
    "Put a note in Notes reminding me to call Omar tomorrow.",
    "Make beach.png on my desktop half its size.",
    "Kill whatever is running on port 3000.",
    "Make me a word document with a packing list for a beach trip and save it on the desktop.",
    "Prepare a five slide deck on why short daily walks help focus, with sources.",
    "Research the best standing desks under 500 dollars and put them in a comparison spreadsheet.",
    "Go through my Downloads and sort everything into folders by type.",
]
AGENT = [
    "Fix the failing tests in my voice assistant repo.",
    "Add a dark mode toggle to the settings page of my quellbot project.",
    "Build me a small web app that tracks my daily habits.",
    "Refactor Nova's shell tool so it streams output while the command runs.",
    "Ask Codex why my build keeps failing.",
    "Write a Python scraper for flight prices that runs every morning and emails me the cheapest.",
]


def first_tools(said):
    b = cb.nova_brain.Brain(types.SimpleNamespace(model="claude-haiku-5-5", effort="low", fast=False, key=None),
                            cb.KeyRing(None), cb.nova_overlay_state.NullOverlay())
    b.archive = lambda *a, **k: None
    b.run_tool = lambda *a, **k: "Not run."
    b.early_tool = lambda *a, **k: "Not run."
    b.start_streamed_act = b.feed_streamed_act = lambda *a, **k: None
    b.history = [{"role": "user", "content": [T("[context] Monday 21 December 2026, 14:00"), T(P.said_block(said))]}]
    out, res = queue.Queue(), {}
    b._stream(out, res, threading.Event())
    if res.get("error"):
        return ["ERROR"]
    return [x.name for x in res["message"].content
            if getattr(x, "type", "") in ("tool_use", "server_tool_use")] or ["(words)"]


def main(tries=1):
    right = total = 0
    for want, cases in (("self", SELF), ("agent", AGENT)):
        for said in cases:
            for _ in range(tries):
                got = first_tools(said)
                handed = any(t in HANDOFF for t in got)
                ok = handed == (want == "agent")
                right += ok
                total += 1
                print(f"@@ {'ok ' if ok else 'NO '} {want:5} {said[:60]:60} -> {got}", flush=True)
    print(f"@@ {right}/{total} right")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
