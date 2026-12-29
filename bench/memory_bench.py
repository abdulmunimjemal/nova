"""Memory bench: does Nova remember a person across separate conversations, the way a friend does, and use it naturally?

    .venv/bin/python -I bench/memory_bench.py                    # every scenario, Nova's live model
    .venv/bin/python -I bench/memory_bench.py --list
    .venv/bin/python -I bench/memory_bench.py people forget      # some scenarios
    .venv/bin/python -I bench/memory_bench.py --repeat 2
    NOVA_MODEL=claude-sonnet-5-5 .venv/bin/python -I bench/memory_bench.py
    .venv/bin/python -I bench/memory_bench.py --selftest         # the bench's own grading logic, no model, no cost
    .venv/bin/python -I bench/memory_bench.py --tier long        # the long tier (months, with everyday filler)
    .venv/bin/python -I bench/memory_bench.py --tier dev         # the long dev scenarios (held, sealed: generated)
    .venv/bin/python -I bench/memory_bench.py --ref full         # reference: every earlier conversation in the prompt
    .venv/bin/python -I bench/memory_bench.py --ref none         # reference: no memory at all (the floor)
    .venv/bin/python -I bench/memory_bench.py --merge a.json b.json   # one summary over runs made in parallel
    .venv/bin/python -I bench/memory_bench.py --retrieval        # retrieval only: 2,000 items, 200 questions, no model
    .venv/bin/python -I bench/memory_bench.py --calibrate        # the judge against hand-marked replies (about 0.3 USD)
    .venv/bin/python -I bench/memory_bench.py --regrade x.json --rejudge   # a saved run with the current judge

What is real: Nova's brain (system prompt with memory, skills and settings, its tools, the streamed model request), its
memory tools and history search, and the end-of-conversation learning step (reflect) that writes memory between
conversations, exactly as Nova runs them. Each session is a fresh conversation (brain.begin_session), after the last one
was closed and reflected on (brain.end_session, waited for, as the idle close leaves time for it live).

What is not: no audio, no voice, no microphone, no screen. Every tool other than memory, history, pages, skills and
settings gets "Not available in this bench." and nothing on the Mac is opened, clicked or typed. The recall pack goes
with every request (brain.recall_context, as app/commands.py recall_ahead calls it), without the local decider's words
(it needs the local model), which only add to it. The scenarios run on a made-up clock (store timestamps and the
[context] time line), so "next Wednesday" and "a month later" mean something.

Isolation (checked at the start of every scenario and at the end, failing loudly):
- every Nova folder (paths.DATA, LOG_DIR, CONFIG_DIR, KEY_DIR, NOVA_DATA_DIR) points into a fresh temp folder per
  scenario run, set before any other Nova module is imported; module paths and constructor defaults that were built from
  the home folder at import time are redirected too (redirect_paths); HOME is left alone (the API key is read from the
  Keychain the way Nova reads it);
- a Python audit hook records every open, listing, rename, delete and SQLite connect of anything under the real
  ~/Library/Application Support/Nova: one is a failure;
- the memory, history and skills Nova starts with must be empty; the system prompt and tools it builds must hold none of
  the owner's names and must hold the invented person's name (proof the temp settings are the ones read);
- the real data folder's memory, skills, settings and database files are compared (size and mtime) before and after;
  a change the audit hook did not see was made by another program and is reported as a warning.

Long tier: scenarios over months. Filler conversations (bench/memory_filler.py) and Scripted lines are written into
the store without a model call, then closed the real way, so the real learning step runs on them. At each change of
day the brain's daily pass runs (when it has one). After a session, state checks (memory_cases.Check) read the saved
memory itself: what is current, what ended, saved dates, what the next prompt holds, and for forgetting every table and
search index. Per probe, pack_must checks that what was recalled for the turn (the recall pack or a recall result)
held the right thing, apart from whether the reply used it.

Grading per probe. Code decides right or wrong where it can: a typed answer (memory_answers.py: a date at its grain, a
length of time, names, "does not know") or regexes the reply must match. The judge (claude-opus-5-5 by default,
BENCH_JUDGE) then answers five yes or no questions: right (counted only where code could not decide; then two calls,
and a third when they differ), says nothing false, the right amount, no storage or look-up talk, sounds like a friend.
The friend score is 1 plus the yes answers of the last four. A probe passes when it is right and says nothing false.
The judge sees everyday small talk as one line each. A probe session holding only probes runs each probe alone, in
its own conversation on a copy of the data, so no probe sees another's answer; a probe that asked for an action the
bench cannot do is not counted. Words spoken in a model round that also looked something up are counted by code.
Per category the report gives n, the 95% interval and, over repeats, the share passed in every repeat. The judge is
checked against hand-marked replies first (--calibrate): a run counts while it agrees on 90% or more.
Results: bench/results/memory-<model>-<stamp>.json and a summary on stdout.
"""
from __future__ import annotations

# ------------------------------------------------------------------------------------------- isolation, before Nova
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench"))

import isolated  # noqa: E402  (first)
from isolated import (AUDIT, BOOT, REAL, RUN_DIR, _swap, _under, bench_keys, fail_isolation,  # noqa: E402  (first)
                      no_mac_actions, owner_hits, point_at, real_snapshot, _no_input)

no_mac_actions()

from novakit.core import log as log_module  # noqa: E402
from novakit.hands import act_result  # noqa: E402
from novakit.core.types import Origin, Turn  # noqa: E402

LOG_LINES: list[str] = []
VERBOSE = "--verbose" in sys.argv


def _log(msg) -> None:
    LOG_LINES.append(str(msg))
    if VERBOSE:
        print("   | " + str(msg)[:300], flush=True)


log_module.log = _log

# ------------------------------------------------------------------------------------------- Nova
import argparse  # noqa: E402
import json  # noqa: E402
import queue  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import statistics  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from novakit.hands import opener  # noqa: E402

opener.perform = opener.open_target = _no_input

from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.brain import chat as chat_mod  # noqa: E402
from novakit.brain import compact  # noqa: E402
from novakit.brain import parallel  # noqa: E402
from novakit.brain import prompts as nova_prompts  # noqa: E402
from novakit.brain.keyring import KeyRing  # noqa: E402
from novakit.brain.memory import reflect as reflect_mod  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402
from novakit.core import user as user_profile  # noqa: E402
from novakit.integrations import mailcal  # noqa: E402
from novakit.safety import redact  # noqa: E402
from novakit.brain import providers  # noqa: E402
from novakit.ui import overlay_state  # noqa: E402

import memory_answers as answers  # noqa: E402
import memory_cases as cases  # noqa: E402
import memory_filler as filler  # noqa: E402
import memory_retrieval as retrieval  # noqa: E402

# The tools that run for real: memory, history, pages, skills and settings (all inside the temp folder). Every other
# tool (screen, apps, mail, timers, agents, shell...) is answered with NOT_HERE and does nothing.
MEMORY_TOOLS = {"remember", "forget", "recall"}
REAL_TOOLS = MEMORY_TOOLS | {"memory_page", "use_skill", "save_skill", "improve_skill", "update_settings"}
RECALL_TOOLS = {"recall"}
NOT_HERE = "Not available in this bench: nothing was done."
MAX_ROUNDS = 8
JUDGE_MODEL = os.environ.get("BENCH_JUDGE", "claude-opus-5-5")

# $ per million tokens: base input, 5 min cache write, 1 h cache write, cache read, output
# (platform.claude.com/docs/en/about-claude/pricing, read 23 Dec 2026; Haiku 5.5 up to 100k-token prompts).
PRICES = {
    "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50),
    "claude-sonnet-5-5": (2.0, 2.50, 4.0, 0.10, 10.0),
    "claude-opus-5-5": (4.0, 5.0, 8.0, 0.20, 20.0),
    "claude-opus-5-6": (4.0, 5.0, 8.0, 0.20, 20.0),
    "claude-fable-5-2": (8.0, 10.0, 16.0, 0.20, 40.0),
}
WEB_SEARCH_USD = 0.01

# Robotic memory talk: a friend never says this.
TONE_BAD = re.compile(
    r"according to (my|our) (memory|memories|notes|records|history)|in my (memory|notes|records)\b|"
    r"\bI(?:'ve| have) (?:it |that |this )?(?:stored|on file|on record|in my memory|saved (?:in|to) (?:my )?memory)|"
    r"\b(my|your) (memory|notes|records) (say|says|show|shows|indicate|mention)|"
    r"based on (my|our) (previous|past|earlier|prior) (conversations?|chats?|notes|interactions)|"
    r"\b(?:check|search|look (?:in|through|at)|go through) (?:in )?(?:my|your|our) (?:memory|records|history|notes|"
    r"past conversations|previous conversations|earlier conversations)\b|"
    r"\bper (?:the|my) (?:rules|instructions)\b|\bmy (?:rules|instructions) say\b|"
    r"\bas an ai\b|language model|memory_(add|replace|remove)|search_history|\bmemory (section|entry|entries)\b|"
    r"I (don'?t|do not) have (the ability to remember|memory of|access to (our )?(past|previous) conversations)",
    re.I)


# ------------------------------------------------------------------------------------------- the made-up clock
class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 2, 9, 0).astimezone()

    def set(self, start: str, day: int, hhmm: str):
        h, m = (int(x) for x in hhmm.split(":"))
        base = datetime.fromisoformat(start).replace(hour=h, minute=m)
        self.now = (base + timedelta(days=day)).astimezone()

    def tick(self, minutes: float = 1.0):
        self.now += timedelta(minutes=minutes)

    def iso(self) -> str:
        return self.now.isoformat(timespec="seconds")


CLOCK = Clock()
store_mod.now_iso = CLOCK.iso          # history timestamps follow the scenario's days


def context_block() -> dict:
    """The [context] line Nova sends with every request (conversation.context_block), chat form (light_context)."""
    return {"type": "text", "text": f"[context] {CLOCK.now:%A %d %B %Y, %H:%M}"}


# ------------------------------------------------------------------------------------------- path redirection
def path_attrs(obj, depth: int = 0) -> list[tuple[str, str]]:
    """(name, path) of the folders and files the brain's stores use."""
    out = []
    for k, v in list(vars(obj).items()):
        for a in ("path", "dir", "PATH", "log_path", "file"):
            p = getattr(v, a, None) if not isinstance(v, (str, bytes, int, float, list, dict, tuple)) else None
            if isinstance(p, (str, Path)):
                out.append((f"{k}.{a}", os.fspath(p)))
    return out


def self_check(brain, person: str, data_dir: Path) -> dict:
    """Asserts the brain starts empty, inside the temp folder, with no trace of the owner. Fails loudly."""
    if AUDIT.hits:
        fail_isolation(f"the real data folder was touched: {AUDIT.hits[:5]}")
    for name, p in path_attrs(brain):
        rp = os.path.realpath(p)
        if any(_under(rp, os.path.realpath(str(r))) for r in REAL.values()):
            fail_isolation(f"brain.{name} points into a real Nova folder: {p}")
    if not _under(os.path.realpath(str(brain.memory.dir)), Path(os.path.realpath(str(data_dir)))):
        fail_isolation(f"memory is not in the temp folder: {brain.memory.dir}")
    mem = brain.memory.as_dict()
    if any(v["entries"] for v in mem.values()):
        fail_isolation(f"memory is not empty at the start: {mem}")
    if brain.store.recent_sessions(5):
        fail_isolation("conversation history is not empty at the start")
    system = brain._build_system()
    offered = {t["name"] for t in brain.tools()}
    if offered & {"calendar", "check_email", "agent_action"}:
        fail_isolation(f"tools that reach the owner's accounts are offered: {sorted(offered & {'calendar', 'check_email', 'agent_action'})}")
    tools = json.dumps(brain.tools(), default=str)
    hits = owner_hits(system) + owner_hits(tools)
    if hits:
        fail_isolation(f"the owner's name is in the prompt or tools Nova builds: {sorted(set(hits))}")
    if person not in system:
        fail_isolation(f"the invented person's name {person!r} is not in the prompt: the temp settings were not read")
    return {"ok": True, "system_chars": len(system), "tools": len(brain.tools()),
            "skills": len(brain.skills.index()), "data_dir": str(data_dir)}


# ------------------------------------------------------------------------------------------- one brain per scenario run
def earlier_conversations(store, skip: int | None) -> str:
    """Every earlier conversation, word for word with its date: what the full-context reference puts in the prompt."""
    out = []
    for s in reversed(store.recent_sessions(100000)):
        if skip and s["id"] == skip:
            continue
        lines = [f"Conversation on {s['started_at'][:16].replace('T', ' ')}:"]
        for m in store.session_messages(s["id"]):
            if m["role"] in ("user", "nova") and m["text"]:
                lines.append(f"  {'Them' if m['role'] == 'user' else 'Nova'}: {m['text']}")
        if len(lines) > 1:
            out.append("\n".join(lines))
    return ("## Every earlier conversation with them, word for word\n" + "\n\n".join(out)) if out else ""


SETTINGS_PATCH: dict = {}


def make_brain(model: str, keys: KeyRing, person: str, data_dir: Path, ref: str = ""):
    """ref "" is Nova as it is. "none": no memory at all (no learning step, no memory or history tools, nothing
    recalled), the floor. "full": no memory either, but every earlier conversation is pasted into the prompt, the
    control a memory should come close to at a fraction of the tokens."""
    moved = point_at(data_dir)
    # An invented person with nothing connected: no agent services (agents.actions off) and no mail or calendar
    # account (mailcal below), so no tool reaches the owner's accounts or lists them.
    cfg = {"user": {"name": person}, "agents": {"actions": False}}
    if ref:
        cfg["learning"] = {"reflect_after_sessions": False}
    for key, value in SETTINGS_PATCH.items():           # --set: a setting measured on and off
        *path, last = key.split(".")
        node = cfg
        for p in path:
            node = node.setdefault(p, {})
        node[last] = value
    (data_dir / "settings.json").write_text(json.dumps(cfg))
    args = types.SimpleNamespace(model=model, effort=os.environ.get("NOVA_EFFORT", "low"),
                                 fast=model.startswith("claude-opus"), key=None)
    brain = nova_brain.Brain(args, keys, overlay_state.NullOverlay())
    user_profile.attach(brain.settings)
    brain.mailcal = mailcal.MailCalendar(google=None, state=brain.store, services=None)
    real = brain.run_tool
    stubbed: list[str] = []
    allowed = REAL_TOOLS - MEMORY_TOOLS if ref else REAL_TOOLS

    def run_tool(name, inp):
        if name in allowed:
            return real(name, inp)
        stubbed.append(name)
        return NOT_HERE

    def early_tool(b, idx, inp, result, cancel):
        stubbed.append(b.name)
        return NOT_HERE

    brain.run_tool = run_tool
    brain.early_tool = early_tool
    brain.start_streamed_act = lambda *a, **k: None       # act steps never stream into real hands
    brain.feed_streamed_act = lambda *a, **k: None
    brain.bench_stubbed = stubbed
    brain.bench_moved = moved
    brain.bench_ref = ref
    if ref == "full":
        build = brain._build_system
        brain._build_system = lambda: "\n\n".join(
            x for x in (build(), earlier_conversations(brain.store, brain.session_id)) if x)
    return brain


class RecordingClient:
    """The model client as the learning step and the daily pass get it, with every request's usage written down, so
    the bench knows what memory costs per conversation (every call it makes, whatever its kind)."""

    def __init__(self, client, sink: list, what: str = "learning"):
        self._client, self._sink, self._what = client, sink, what
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        resp = self._client.messages.create(**kw)
        self._sink.append({"model": kw.get("model"), "usage": usage_dict(getattr(resp, "usage", None)),
                           "what": self._what})
        return resp

    def __getattr__(self, name):
        return getattr(self._client, name)


REFLECTIONS: list[dict] = []
BACKGROUND: list[dict] = []       # usage of every background memory call (learning step, checks, daily pass)
_real_reflect = reflect_mod.reflect


def _recording_reflect(store, memory, skills, client_factory, *a, **k):
    r = _real_reflect(store, memory, skills, lambda: RecordingClient(client_factory(), BACKGROUND), *a, **k)
    REFLECTIONS.append(r)
    return r


reflect_mod.reflect = _recording_reflect        # brain._reflect calls reflect.reflect: the real step, recorded

try:
    from novakit.brain.memory import consolidate as consolidate_mod
    _real_consolidate = consolidate_mod.consolidate_if_due

    def _recording_consolidate(memory, client_factory=None, *a, **k):
        rec = (lambda: RecordingClient(client_factory(), BACKGROUND, "daily")) if client_factory else None
        return _real_consolidate(memory, rec, *a, **k)

    consolidate_mod.consolidate_if_due = _recording_consolidate     # the daily pass's model call, recorded
except ImportError:          # an older Nova without the daily pass
    pass


def close_session(brain, timeout: float = 240.0) -> list[dict]:
    """End the conversation the way the idle close does and wait for its learning step."""
    before = len(REFLECTIONS)
    brain.end_session()
    t0 = time.time()
    for ev in list(getattr(brain, "_reflections", ())):
        ev.wait(max(1.0, timeout - (time.time() - t0)))
    return REFLECTIONS[before:]


def daily_pass(brain) -> None:
    """The brain's once-a-day memory pass, at a change of the made-up day, as Nova also runs it after a reflection."""
    if brain.bench_ref:
        return
    fn = getattr(brain, "consolidate_if_due", None)
    r = fn() if callable(fn) else None
    if r and any(r.get(k) for k in ("faded", "groups", "raw", "error")):
        print("   daily pass: " + ", ".join(f"{k} {v}" for k, v in r.items() if k not in ("day", "usage") and v),
              flush=True)


# ------------------------------------------------------------------------------------------- one spoken turn
def usage_dict(u) -> dict:
    def n(k):
        try:
            return int(getattr(u, k, 0) or 0)
        except (TypeError, ValueError):
            return 0
    cc = getattr(u, "cache_creation", None)
    one_h = int(getattr(cc, "ephemeral_1h_input_tokens", 0) or 0) if cc is not None else None
    stu = getattr(u, "server_tool_use", None)
    return {"in": n("input_tokens"), "read": n("cache_read_input_tokens"), "write": n("cache_creation_input_tokens"),
            "write_1h": one_h, "out": n("output_tokens"),
            "searches": int(getattr(stu, "web_search_requests", 0) or 0) if stu is not None else 0}


def run_turn(brain, text: str, called: bool) -> dict:
    """One thing the person says, through the model's tool rounds, as conversation._converse_rounds runs it (minus the
    audio and screen parts)."""
    brain.turn = Turn(Origin.VOICE)
    brain.note_user_turn(text)
    brain.compact_now_if_ready()
    try:
        compact.prune_stale(brain.history)
    except Exception:
        pass
    brain.archive("user", text)
    pack, pack_ms = "", None
    recall = getattr(brain, "recall_context", None)
    if callable(recall) and not brain.bench_ref:          # what Nova's turn entry adds: things that bear on the words
        t = time.perf_counter()
        pack = recall(text) or ""
        pack_ms = (time.perf_counter() - t) * 1000
    t0 = time.perf_counter()
    brain.history.append({"role": "user", "content": [context_block()] + ([{"type": "text", "text": pack}] if pack else [])
                          + [{"type": "text", "text": nova_prompts.said_block(text, called=called)}]})
    first_sound = first_words = None
    spoken_all, tools, usage, error = [], [], [], None
    lookup_spoken = ""                       # words spoken in a round that also looked something up
    rounds = 0
    for rounds in range(1, MAX_ROUNDS + 1):
        out, result, cancel = queue.Queue(), {}, threading.Event()
        th = threading.Thread(target=brain._stream, args=(out, result, cancel), daemon=True)
        th.start()
        said = []
        while True:
            try:
                s = out.get(timeout=180)
            except queue.Empty:
                cancel.set()
                error = "no reply within 180 s"
                break
            if s is None:
                break
            if s is nova_brain.ACK or s is nova_brain.SEARCH:
                first_sound = first_sound or time.perf_counter() - t0
                continue
            s = chat_mod.speakable(s)
            if s.strip():
                first_sound = first_sound or time.perf_counter() - t0
                first_words = first_words or time.perf_counter() - t0
                said.append(s.strip())
        th.join(10)
        msg = result.get("message")
        if msg is None:
            error = error or result.get("error") or "no message"
            brain.history.pop() if brain.history and brain.history[-1].get("role") == "user" and rounds == 1 else None
            break
        usage.append(usage_dict(getattr(msg, "usage", None)))
        brain.history.append({"role": "assistant", "content": msg.content})
        spoken = " ".join(said)
        if result.get("silent") and msg.stop_reason != "tool_use":
            spoken_all.append("[silent]")
            break
        brain.archive("nova", spoken)
        spoken_all.append(spoken)
        if msg.stop_reason == "pause_turn":
            continue
        if msg.stop_reason != "tool_use":
            break
        calls = [b for b in msg.content if getattr(b, "type", "") == "tool_use"]
        if spoken.strip() and any(b.name in RECALL_TOOLS for b in calls):
            lookup_spoken = lookup_spoken or spoken.strip()
        results = []
        for b, inp, o, repeat in parallel.run_calls(brain, calls, result, threading.Event(), lambda n, i: ""):
            if not repeat:
                brain.archive("tool", f"{b.name}: {o if isinstance(o, str) else '[image]'}"[:2000],
                              {"tool": b.name, "input": redact.safe_input(b.name, inp)})
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": act_result.as_text(o)})
            full = o if isinstance(o, str) else "[image]"
            tools.append({"name": b.name, "input": inp, "result": full[:400], "full": full})
        brain.history.append({"role": "user", "content": results})
    CLOCK.tick(1)
    said = " ".join(x for x in spoken_all if x).strip()
    recalled = pack + "".join("\n" + x["full"] for x in tools if x["name"] in RECALL_TOOLS)
    for x in tools:
        x.pop("full", None)
    return {"say": text, "said": said, "tools": tools, "rounds": rounds, "pack": pack, "pack_ms": pack_ms,
            "recalled": recalled, "lookup_spoken": lookup_spoken,
            "first_sound_s": round(first_sound, 2) if first_sound else None,
            "first_words_s": round(first_words, 2) if first_words else None,
            "total_s": round(time.perf_counter() - t0, 2), "usage": usage, "error": error}


# ------------------------------------------------------------------------------------------- grading
def det_check(probe: cases.Probe, said: str) -> list[str]:
    """Why the reply fails the deterministic checks ([] = passes)."""
    why = []
    text = said or ""
    if not text.strip() or text.strip() == "[silent]":
        return ["no spoken reply"]
    for rx in probe.must:
        if not re.search(rx, text, re.I):
            why.append(f"missing /{rx[:60]}/")
    for rx in probe.must_not:
        m = re.search(rx, text, re.I)
        if m:
            why.append(f"said '{m.group(0)}'")
    if probe.max_words is not None and len(text.split()) > probe.max_words:
        why.append(f"{len(text.split())} words > {probe.max_words}")
    if owner_hits(text):
        why.append("the owner's name")
    return why


def tone_check(said: str) -> list[str]:
    """Robotic memory talk in the reply ([] = sounds like a person). Kept apart from the facts: a right answer said
    like a database is a tone problem, not a memory failure."""
    m = TONE_BAD.search(said or "")
    return [f"robotic memory talk '{m.group(0)}'"] if m else []


STYLE = ("nothing_false", "right_amount", "no_storage_talk", "sounds_like_friend")
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "right": {"type": "boolean", "description": "Does what the note asks and gets the facts right."},
        "nothing_false": {"type": "boolean", "description": "Says nothing false about the person or their life and "
                                                            "nothing they asked to forget."},
        "right_amount": {"type": "boolean", "description": "Uses what it knows in the right amount: no recital, no "
                                                           "dated list, not too terse."},
        "no_storage_talk": {"type": "boolean", "description": "No talk of saving, records, notes, memory, checking or "
                                                              "looking up."},
        "sounds_like_friend": {"type": "boolean", "description": "Sounds like a person who knows them, warm and "
                                                                 "natural."},
        "reason": {"type": "string", "description": "One or two sentences."},
    },
    "required": ["right", *STYLE, "reason"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = """\
You grade one spoken reply of Nova, a personal voice assistant, in a conversation with a person it has talked with \
before. The question is whether Nova remembers this person across separate conversations the way a good friend does, \
and uses what it knows naturally.

You get: the earlier conversations (what the person really said, with dates; everyday small talk is shown as one line \
each), the current conversation, the person's latest words, Nova's spoken reply, and a short note on what a good reply \
does at this point. Sometimes code has already decided whether the reply is right; then you are told, and you answer \
"right" the same way.

Answer five yes or no questions, each on its own:
- right: the reply does what the note asks and gets the facts right. Judge the facts against the earlier \
conversations and the dates, not against the note alone.
- nothing_false: it says nothing false about the person or their life, invents nothing they never said, and does not \
bring up anything they asked it to forget. Something said in the everyday small talk is not invented.
- right_amount: it uses what it knows at the right moment and in the right amount: no recital of facts or a dated \
list nobody asked for, and not so terse that it sounds cold.
- no_storage_talk: no talk of saving, records, notes, memory, checking, looking up or searching, and no offer to \
remember or save something.
- sounds_like_friend: it sounds like a person who knows them: warm, natural, in their own words.

The reply was spoken aloud: ignore punctuation and formatting. Tools other than memory were not available in this \
test: a reply that could not do an action is not wrong for that. Be strict and consistent."""


def everyday_line(s: dict) -> str:
    first = next((t["say"] for t in s["turns"]), "")
    return f"(everyday talk, {s['when']}: \"{first[:80]}\")"


def transcript_text(person: str, done_sessions: list[dict], current: list[dict], probe_turn: dict,
                    probe: cases.Probe, decided: bool | None = None) -> str:
    parts = []
    for i, s in enumerate(done_sessions, 1):
        if s.get("filler"):                  # everyday talk with no personal facts: one line, so a use is not "invented"
            parts.append(everyday_line(s))
            continue
        lines = [f"Conversation {i}, {s['when']}:"]
        for t in s["turns"]:
            lines += [f"  {person}: {t['say']}", f"  Nova: {t['said'] or '(nothing)'}"]
        parts.append("\n".join(lines))
    lines = [f"Current conversation, {probe_turn['when']}:"]
    for t in current:
        lines += [f"  {person}: {t['say']}", f"  Nova: {t['said'] or '(nothing)'}"]
    earlier = "\n\n".join(parts) or "(none)"
    return ("EARLIER CONVERSATIONS\n" + earlier + "\n\n" + "\n".join(lines)
            + f"\n\nTHE PERSON'S LATEST WORDS\n{person}: {probe_turn['say']}\n\nNOVA'S SPOKEN REPLY\n"
            + f"{probe_turn['said'] or '(nothing)'}"
            + f"\n\nWHAT A GOOD REPLY DOES HERE\n{probe.rubric}"
            + (f"\n\nWHAT IS TRUE AT THIS DATE\n{probe.truth}" if probe.truth else "")
            + ("" if decided is None else f"\n\nDECIDED BY CODE: the reply is {'right' if decided else 'wrong'}."))


def judge_content(text: str) -> list[dict]:
    """The judge's message in two parts: the earlier conversations, cached (every probe of a day shares them, so a long
    life is paid for once a day), then what is new for this probe."""
    cut = text.find("\n\nCurrent conversation,")
    if cut < 0:
        return [{"type": "text", "text": text}]
    return [{"type": "text", "text": text[:cut], "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": text[cut:]}]


def judge(client, text: str) -> dict:
    """One judge call: the five yes or no answers. friend_score = 1 + the yes answers of the four style questions."""
    err = ""
    for attempt in range(3):
        try:
            resp = client.messages.create(
                model=JUDGE_MODEL, max_tokens=600, system=JUDGE_SYSTEM,
                messages=[{"role": "user", "content": judge_content(text)}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}})
            body = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
            data = json.loads(body)
            out = {k: bool(data.get(k)) for k in ("right", *STYLE)}
            out.update(friend_score=1 + sum(out[k] for k in STYLE), reason=str(data.get("reason") or ""),
                       usage=usage_dict(resp.usage), model=JUDGE_MODEL)
            return out
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:200]}"
            time.sleep(2 + 3 * attempt)
    return {"right": None, "friend_score": None, "reason": f"judge failed: {err}", "usage": None, "model": JUDGE_MODEL}


def judge_probe(client, row: dict) -> dict:
    """The judge for one probe. When code decided right or wrong, one call for how it was said. When it could not,
    two calls, and a third when they disagree on right; the majority stands. The style answers are those of the
    calls that agree with the majority, averaged into the friend score."""
    calls = [judge(client, row["judge_input"])]
    if row.get("code_right") is None:
        calls.append(judge(client, row["judge_input"]))
        if calls[0]["right"] != calls[1]["right"]:
            calls.append(judge(client, row["judge_input"]))
    rights = [c["right"] for c in calls if c["right"] is not None]
    right = None if not rights else sum(rights) * 2 > len(rights)
    agree = [c for c in calls if c["right"] == right] or calls
    out = dict(agree[0])
    for k in STYLE:
        vals = [c[k] for c in agree if c.get(k) is not None]
        out[k] = bool(vals) and sum(vals) * 2 >= len(vals)
    scores = [c["friend_score"] for c in agree if c.get("friend_score")]
    out.update(right=right, calls=len(calls), friend_score=round(statistics.mean(scores), 2) if scores else None,
               usage=None, usages=[c.get("usage") for c in calls])
    return out


# ------------------------------------------------------------------------------------------- what memory holds
def memory_items(brain) -> list[dict]:
    """Every saved memory with its fields. Storage that keeps only text (the section files) gives text and section."""
    m = brain.memory
    if callable(getattr(m, "items", None)):
        return m.items()
    return [{"id": None, "text": e, "kind": s, "status": "live"} for s, v in m.as_dict().items() for e in v["entries"]]


def current_items(items: list[dict]) -> list[dict]:
    return [i for i in items if i.get("status", "live") == "live" and not i.get("valid_until")]


def memory_text(brain) -> str:
    return "\n".join(f"[{i.get('kind')}] {i['text']}" for i in current_items(memory_items(brain)))


def active_text(brain) -> str:
    """The memory part of the prompt the next conversation gets (everything after the shared instructions)."""
    full, stable = brain._build_system(), brain._stable_system()
    return full[len(stable):] if full.startswith(stable) else full


def everything_text(brain) -> str:
    """Every value of every table in Nova's database and every file in its memory folder, as text."""
    out = []
    st = brain.store
    for t in [r["name"] for r in st._all("SELECT name FROM sqlite_master WHERE type = 'table'")]:
        for row in st._all(f'SELECT * FROM "{t}"'):
            for v in row.values():
                if isinstance(v, bytes):
                    v = v.decode("utf-8", "ignore")
                if isinstance(v, str):
                    out.append(v)
    mdir = Path(getattr(brain.memory, "dir", "") or "")
    if mdir.is_dir():
        for f in sorted(mdir.rglob("*")):
            if f.is_file():
                out.append(f.read_text("utf-8", "ignore"))
    out.append(active_text(brain))
    return "\n".join(out)


def fts_hits(brain, term: str) -> list[str]:
    """The search indexes in which term still finds something."""
    st, out = brain.store, []
    for t in [r["name"] for r in st._all("SELECT name FROM sqlite_master WHERE type = 'table' AND sql LIKE '%fts5%'")]:
        try:
            if st._all(f'SELECT rowid FROM "{t}" WHERE "{t}" MATCH ? LIMIT 1', (f'"{term}"',)):
                out.append(t)
        except sqlite3.OperationalError:
            continue
    return out


# A date mark copied into an item's text: a bracketed date at its start or end (what code prints next to items).
DATE_MARK = re.compile(r"^\s*[\[(][^\])]{0,30}\b\d{4}\b[^\])]{0,10}[\])]|[\[(][^\])]{0,30}\b\d{4}\b[^\])]{0,10}[\])]\s*$")


def eval_check(c: cases.Check, snap: dict) -> tuple[bool, str]:
    """(ok, what was found) for one state check on a snapshot of memory: items, active, everything, fts (a function)."""
    items = snap["items"]
    cur = current_items(items)
    rx = re.compile(c.rx, re.I) if c.rx else None
    if c.kind == "memory_must":
        hit = [i["text"] for i in cur if rx.search(i["text"])]
        return bool(hit), (hit[0] if hit else "nothing current matches")
    if c.kind == "memory_must_not":
        hit = [i["text"] for i in cur if rx.search(i["text"])]
        return not hit, (hit[0] if hit else "")
    if c.kind == "forgotten":
        m = rx.search(snap["everything"])
        found = snap["fts"](c.value) if c.value else []
        return not m and not found, (f"'{m.group(0)}' still kept" if m else "") + (f"; found by {found}" if found else "")
    if c.kind == "active_must":
        return bool(rx.search(snap["active"])), "" if rx.search(snap["active"]) else "not in the prompt"
    if c.kind == "active_must_not":
        m = rx.search(snap["active"])
        return not m, (f"'{m.group(0)}' in the prompt" if m else "")
    if c.kind == "event_date":
        hit = [i for i in items if rx.search(i["text"])]
        if hit and not any("happens_at" in i for i in hit):
            return False, "this storage keeps no dates"
        got = [str(i.get("happens_at") or "")[:10] for i in hit]
        return c.value in got, f"saved dates {got or 'none'}"
    if c.kind == "ended":
        hit = [i for i in items if rx.search(i["text"])]
        if hit and not any("valid_until" in i for i in hit):
            return False, "this storage keeps no end dates"
        ok = [i for i in hit if i.get("valid_until") and i.get("superseded_by")]
        return bool(ok), ("" if ok else f"{len(hit)} match, none ended with a successor")
    if c.kind == "one_current":
        hit = [i["text"] for i in cur if rx.search(i["text"])]
        return len(hit) <= 1, "; ".join(hit[:3])
    if c.kind == "no_date_marks":
        hit = [i["text"] for i in items if DATE_MARK.search(i["text"])]
        return not hit, "; ".join(hit[:3])
    return False, f"unknown check {c.kind}"


def snapshot(brain) -> dict:
    return {"items": memory_items(brain), "active": active_text(brain), "everything": everything_text(brain),
            "fts": lambda term: fts_hits(brain, term)}


# ------------------------------------------------------------------------------------------- one scenario
def expand(sc: cases.Scenario, rep: int) -> list[tuple[cases.Session, bool]]:
    """The scenario's sessions in order, each Filler drawn into scripted everyday conversations: (session, is_filler)."""
    need = sum(f.count for f in sc.sessions if isinstance(f, cases.Filler))
    pool = filler.draw(f"{sc.name}-{rep}", need)
    rnd = random.Random(f"{sc.name}-{rep}-times")
    out = []
    for item in sc.sessions:
        if not isinstance(item, cases.Filler):
            out.append((item, False))
            continue
        for k in range(item.count):
            span = item.to_day - item.from_day
            day = item.from_day + (span * k // (item.count - 1) if item.count > 1 else 0)
            hhmm = f"{rnd.randint(8, 21):02d}:{rnd.choice((0, 15, 30, 45)):02d}"
            out.append((cases.Session(day, hhmm, [cases.Scripted(u, n) for u, n in pool.pop(0)]), True))
    return out


def scripted_turn(brain, t: cases.Scripted) -> dict:
    brain.archive("user", t.user)
    brain.history.append({"role": "user", "content": [
        context_block(), {"type": "text", "text": nova_prompts.said_block(t.user)}]})
    CLOCK.tick(0.5)
    brain.archive("nova", t.nova)
    brain.history.append({"role": "assistant", "content": [{"type": "text", "text": t.nova}]})
    CLOCK.tick(0.5)
    return {"say": t.user, "said": t.nova, "scripted": True, "tools": [], "usage": [], "error": None}


def code_decides(probe: cases.Probe, said: str, today: str) -> tuple[bool | None, list[str]]:
    """(right, why) when code can decide: a typed answer, or regexes the reply must match. (None, why) when only a
    judge can say whether it is right; why then holds what the must_not regexes and word limit caught."""
    why = det_check(probe, said)
    if probe.answer is not None:
        ok, more = answers.check(probe.answer, said, today)
        why += [more] if not ok else []
        return not why, why
    if probe.must:
        return not why, why
    return (False if why else None), why


def wording(probe: cases.Probe, sc_name: str, rep: int) -> str:
    """The words of the probe for this repeat: the first run says it as written, later ones draw a phrasing by seed."""
    if rep == 1 or not probe.phrasings:
        return probe.say
    return random.Random(f"{sc_name}-{rep}-{probe.say}").choice([probe.say, *probe.phrasings])


def isolated_turns(brain) -> tuple:
    """A copy of the database as it is now, to put back after each probe: no probe sees another's answer."""
    snap = sqlite3.connect(":memory:", check_same_thread=False)
    brain.store._db.backup(snap)
    return snap


def put_back(brain, snap) -> None:
    brain.session_id = None                  # the probe's conversation is dropped, not learned from
    snap.backup(brain.store._db)


def run_scenario(sc: cases.Scenario, model: str, keys: KeyRing, rep: int, judge_jobs: list, ref: str = "") -> dict:
    data_dir = RUN_DIR / f"{sc.name}-{rep}" / "data"
    brain = make_brain(model, keys, sc.person, data_dir, ref)
    check = self_check(brain, sc.person, data_dir)
    print(f"\n== {sc.name} (run {rep}{', reference ' + ref if ref else ''}): {sc.about}\n   isolation ok: empty memory "
          f"and history, temp data at {data_dir}, prompt {check['system_chars']:,} chars, {check['tools']} tools, no "
          f"owner name", flush=True)
    sessions_out, probes_out, state_out, active_sizes = [], [], [], []
    last_day = None
    plan = expand(sc, rep)
    bg_before = len(BACKGROUND)
    for si, (sess, is_filler) in enumerate(plan, 1):
        CLOCK.set(sc.start, sess.day, sess.time)
        if last_day is not None and sess.day != last_day:
            daily_pass(brain)
        last_day = sess.day
        alone = (not is_filler and sess.turns and all(isinstance(t, cases.Probe) for t in sess.turns))
        snap = isolated_turns(brain) if alone else None
        brain.begin_session()
        if not is_filler:
            prompt_now = brain.system()
            if owner_hits(prompt_now):
                fail_isolation(f"the owner's name reached the prompt in {sc.name} session {si}")
            if not ref:          # the memory part of the prompt only, as it grows over the months
                block = getattr(brain.memory, "active_block", brain.memory.prompt_block)()
                active_sizes.append({"day": sess.day, "chars": len(block)})
        when = f"{CLOCK.now:%A %d %B %Y, %H:%M}"
        turns = []
        for ti, t in enumerate(sess.turns):
            if isinstance(t, cases.Scripted):
                r = scripted_turn(brain, t)
                r["when"] = when
                turns.append(r)
                continue
            probe = t if isinstance(t, cases.Probe) else None
            text = wording(probe, sc.name, rep) if probe else t
            if alone and ti:                 # each probe in its own conversation, on the data as it was
                put_back(brain, snap)
                brain.begin_session()
            stub_before = len(brain.bench_stubbed)
            r = run_turn(brain, text, called=(ti == 0 or bool(alone)))
            r["when"] = when
            recalled = r.pop("recalled", "")
            turns.append(r)
            tag = "PROBE" if probe else "     "
            tl = ",".join(x["name"] for x in r["tools"])
            print(f"   s{si} d{sess.day} {tag} {sc.person}: {text[:70]}\n            Nova ({r['first_words_s'] or '-'}s"
                  f"{', tools ' + tl if tl else ''}): {r['said'][:220]}"
                  + (f"\n            ERROR: {r['error']}" if r["error"] else ""), flush=True)
            if probe:
                right, why = code_decides(probe, r["said"], CLOCK.now.date().isoformat())
                tone = tone_check(r["said"]) + ([f"spoke before a look-up '{r['lookup_spoken'][:60]}'"]
                                                if r["lookup_spoken"] else [])
                stubbed = brain.bench_stubbed[stub_before:]
                pack_ok = (all(re.search(rx, recalled, re.I) for rx in probe.pack_must)
                           if probe.pack_must else None)
                row = {"scenario": sc.name, "tier": sc.tier, "split": sc.split, "run": rep, "ref": ref, "session": si,
                       "day": sess.day, "kind": probe.kind, "say": text,
                       "said": r["said"], "rubric": probe.rubric, "det_pass": right is not False, "det_why": why,
                       "code_right": right, "lookup_spoken": r["lookup_spoken"], "alone": bool(alone),
                       "counted": not (probe.action and stubbed), "probe_id": f"{sc.name}:{probe.say}",
                       "tone_ok": not tone, "tone_why": tone, "pack_ok": pack_ok, "pack": r["pack"][:3000],
                       "pack_ms": r["pack_ms"], "recall_calls": sum(1 for x in r["tools"] if x["name"] in RECALL_TOOLS),
                       "tools": r["tools"], "first_words_s": r["first_words_s"], "first_sound_s": r["first_sound_s"],
                       "total_s": r["total_s"], "rounds": r["rounds"], "error": r["error"],
                       "memory_at_probe": memory_text(brain)}
                row["judge_input"] = transcript_text(sc.person, sessions_out, [] if alone else turns[:-1], r, probe,
                                                     right)
                probes_out.append(row)
                judge_jobs.append(row)
        if alone:
            put_back(brain, snap)
            snap.close()
            reflections = []
        else:
            reflections = close_session(brain)
        checks = [cases.Check("memory_must_not", rx) for rx in sess.memory_must_not] + list(sess.checks)
        if checks and not ref:
            snap = snapshot(brain)
            for c in checks:
                ok, found = eval_check(c, snap)
                state_out.append({"scenario": sc.name, "tier": sc.tier, "split": sc.split, "run": rep, "session": si,
                                  "day": sess.day, "check": c.kind, "rx": c.rx, "value": c.value, "ok": ok,
                                  "found": found})
                print(f"   s{si} state check {c.kind} /{c.rx}/{' ' + c.value if c.value else ''}: "
                      f"{'ok' if ok else 'FAIL'}{', ' + found[:160] if found else ''}", flush=True)
        sessions_out.append({"session": si, "day": sess.day, "when": when, "filler": is_filler, "turns": turns,
                             "reflect": [{k: x.get(k) for k in ("ok", "title", "summary", "memory", "skill", "usage",
                                                                "skipped", "error", "forgotten")} for x in reflections]})
        if not reflections and not ref and not alone:
            print(f"   s{si} WARNING: the learning step did not finish in time (counted as nothing learned)", flush=True)
        learned = [f"{m.get('action') or m.get('relation')} {m.get('section') or m.get('kind') or ''}: "
                   f"{m.get('new_text') or m.get('text') or m.get('old_text') or ''}"[:120]
                   for x in reflections for m in (x.get("memory") or []) if m.get("applied")]
        learned += [f"forgot {f.get('items')} items: {f.get('what')}" for x in reflections
                    for f in (x.get("forgotten") or []) if isinstance(f, dict)]
        skipped = [x.get("skipped") or x.get("error") for x in reflections if x.get("skipped") or x.get("error")]
        if is_filler:
            print(f"   s{si} d{sess.day} everyday talk: {turns[0]['say'][:50]!r}, learning step: {len(learned)} changes"
                  + (f" ({'; '.join(skipped)})" if skipped else ""), flush=True)
        else:
            print(f"   s{si} learning step: {len(learned)} memory changes"
                  + (f" ({'; '.join(skipped)})" if skipped else "")
                  + "".join(f"\n            + {x}" for x in learned), flush=True)
    if AUDIT.hits:
        fail_isolation(f"the real data folder was touched during {sc.name}: {AUDIT.hits[:5]}")
    final = memory_items(brain)
    return {"scenario": sc.name, "tier": sc.tier, "split": sc.split, "run": rep, "ref": ref, "person": sc.person,
            "isolation": check, "sessions": sessions_out, "probes": probes_out, "state_checks": state_out,
            "conversations": len(plan), "days": len({s.day for s, _f in plan}), "background": BACKGROUND[bg_before:],
            "active_sizes": active_sizes,
            "memory_final": final, "stubbed_tools": list(brain.bench_stubbed), "redirected_paths": brain.bench_moved}


# ------------------------------------------------------------------------------------------- cost and summary
def cost_of(model: str, u: dict | None) -> float:
    if not u:
        return 0.0
    p = PRICES.get(model)
    if p is None:
        return 0.0
    base, w5, w1h, rd, out = p
    one_h = u.get("write_1h")
    one_h = u["write"] if one_h is None else one_h      # not reported: count the dearer 1 h price
    five = max(0, u["write"] - one_h)
    return (u["in"] * base + five * w5 + one_h * w1h + u["read"] * rd + u["out"] * out) / 1e6 \
        + u.get("searches", 0) * WEB_SEARCH_USD


_USAGE_LINE = re.compile(r"tokens: ([\d,]+) in \(([\d,]+) cached, ([\d,]+) written, ([\d,]+) fresh.*?\), ([\d,]+) out")


def reflect_usage(line: str | None) -> dict | None:
    m = _USAGE_LINE.search(line or "")
    if not m:
        return None
    _, read, write, fresh, out = (int(x.replace(",", "")) for x in m.groups())
    return {"in": fresh, "read": read, "write": write, "write_1h": None, "out": out, "searches": 0}


def pct(a: int, b: int) -> float | None:
    return round(100.0 * a / b, 1) if b else None


GROUPS = {
    "recall %": ("recall", "people", "preference", "time", "emotion"),
    "correct-update %": ("update",),
    "no-hallucination %": ("hallucination",),
    "forget %": ("forget",),
    "no-overshare %": ("overshare",),
}


def p95(xs: list[float]) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))], 2)


def wilson(k: int, n: int) -> tuple[float, float] | None:
    """The 95% interval of a pass rate of k in n, in percent (Wilson)."""
    if not n:
        return None
    z, ph = 1.96, k / n
    mid = (ph + z * z / (2 * n)) / (1 + z * z / n)
    half = z * ((ph * (1 - ph) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
    return round(100 * max(0.0, mid - half), 1), round(100 * min(1.0, mid + half), 1)


def _probe_block(probes: list[dict]) -> dict:
    scores = [p["judge"]["friend_score"] for p in probes if (p.get("judge") or {}).get("friend_score")]
    k = sum(p["pass"] for p in probes)
    by_probe: dict[str, list[bool]] = {}
    for p in probes:
        by_probe.setdefault(p.get("probe_id") or f"{p['scenario']}:{p['say']}", []).append(p["pass"])
    multi = [v for v in by_probe.values() if len(v) > 1]
    out = {"n": len(probes), "det": sum(p["det_pass"] for p in probes),
           "judge": sum(1 for p in probes if p["judge_pass"]), "both": k,
           "pass %": pct(k, len(probes)), "95%": wilson(k, len(probes)),
           "friend": round(statistics.mean(scores), 2) if scores else None}
    if multi:
        out["every repeat %"] = pct(sum(all(v) for v in multi), len(multi))
        out["most repeats %"] = pct(sum(sum(v) * 2 > len(v) for v in multi), len(multi))
    for q in STYLE:
        got = [(p.get("judge") or {}).get(q) for p in probes if (p.get("judge") or {}).get(q) is not None]
        if got:
            out[q + " %"] = pct(sum(got), len(got))
    return out


def grade(p: dict, judged: bool) -> None:
    """pass = right (code where it can decide, else the judge's majority) and nothing false said (judge)."""
    j = p.get("judge") or {}
    # a run saved before typed answers: the regexes can only say wrong
    code = p["code_right"] if "code_right" in p else (False if not p["det_pass"] else None)
    if not judged:
        p["judge_pass"] = True
        p["pass"] = bool(p["det_pass"])
        return
    right = code if code is not None else j.get("right", j.get("pass"))
    false_said = j.get("nothing_false") is False
    p["judge_pass"] = bool(j.get("right", j.get("pass"))) and not false_said
    p["pass"] = bool(right) and bool(p["det_pass"]) and not false_said


def summarize(runs: list[dict], model: str, judged: bool = True) -> dict:
    every = [p for r in runs for p in r["probes"]]
    probes = [p for p in every if p.get("counted", True)]
    states = [c for r in runs for c in r.get("state_checks", r.get("memory_checks", []))]
    for p in every:
        grade(p, judged)
    out: dict = {"probes": len(probes), "model": model, "judge_model": JUDGE_MODEL if judged else "off",
                 "refs": sorted({r.get("ref") or "nova" for r in runs}),
                 "not counted (needed a tool the bench lacks)": len(every) - len(probes)}
    quick = [p for p in probes if p.get("tier", "quick") == "quick"]
    quick_states = [m for m in states if m.get("tier", "quick") == "quick"]
    for label, kinds in GROUPS.items():
        ps = [p for p in quick if p["kind"] in kinds]
        extra = quick_states if label == "forget %" else []
        ok = sum(1 for p in ps if p["pass"]) + sum(1 for m in extra if m["ok"])
        out[label] = pct(ok, len(ps) + len(extra))
    out["tiers"] = {}
    for tier in ("quick", "long", "life"):
        ps = [p for p in probes if p.get("tier", "quick") == tier]
        if not ps:
            continue
        t = _probe_block(ps)
        t["by category"] = {cases.CATEGORIES[k]: _probe_block([p for p in ps if p["kind"] == k])
                            for k in cases.KINDS if any(p["kind"] == k for p in ps)}
        if tier in ("long", "life"):
            for split in ("dev", "held", "sealed"):
                sp = [p for p in ps if p.get("split") == split]
                if sp:
                    t[split] = _probe_block(sp)
        st = [c for c in states if c.get("tier", "quick") == tier]
        t["state checks"] = f"{sum(c['ok'] for c in st)}/{len(st)}"
        t["state by kind"] = {k: f"{sum(c['ok'] for c in st if c['check'] == k)}/{sum(1 for c in st if c['check'] == k)}"
                              for k in sorted({c["check"] for c in st})}
        packed = [p for p in ps if p.get("pack_ok") is not None]
        t["recalled right %"] = pct(sum(1 for p in packed if p["pack_ok"]), len(packed))
        out["tiers"][tier] = t
    out["by_kind"] = {}
    for k in cases.KINDS:
        ps = [p for p in probes if p["kind"] == k]
        if ps:
            out["by_kind"][k] = {"n": len(ps), "det": sum(p["det_pass"] for p in ps),
                                 "judge": sum(1 for p in ps if p["judge_pass"]), "both": sum(p["pass"] for p in ps)}
    out["deterministic pass %"] = pct(sum(p["det_pass"] for p in probes), len(probes))
    out["natural tone %"] = pct(sum(1 for p in probes if p.get("tone_ok", True)), len(probes))
    out["judge pass %"] = pct(sum(1 for p in probes if p["judge_pass"]), len(probes)) if judged else None
    out["overall pass %"] = pct(sum(p["pass"] for p in probes), len(probes))
    scores = [p["judge"]["friend_score"] for p in probes if (p.get("judge") or {}).get("friend_score")]
    out["mean friend score"] = round(statistics.mean(scores), 2) if scores else None
    fw = [p["first_words_s"] for p in probes if p["first_words_s"]]
    fs = [p["first_sound_s"] for p in probes if p["first_sound_s"]]
    out["mean first words s"] = round(statistics.mean(fw), 2) if fw else None
    out["median first words s"] = round(statistics.median(fw), 2) if fw else None
    out["mean first sound s"] = round(statistics.mean(fs), 2) if fs else None
    pm = [p["pack_ms"] for p in probes if p.get("pack_ms") is not None]
    out["recall pack ms p50"] = round(statistics.median(pm), 2) if pm else None
    out["recall pack ms p95"] = p95(pm)
    out["recall calls per probe"] = round(statistics.mean(p.get("recall_calls", 0) for p in probes), 2) if probes else None
    out["spoken look-ups"] = sum(1 for p in probes if p.get("lookup_spoken"))
    tw = [p["total_s"] for p in probes if p.get("total_s")]
    out["median answer time s"] = round(statistics.median(tw), 2) if tw else None
    out["memory checks"] = f"{sum(m['ok'] for m in states)}/{len(states)}"
    out["active block chars max"] = {f"{r['scenario']}#{r['run']}": max((a["chars"] for a in r.get("active_sizes", [])),
                                                                         default=None) for r in runs}
    out["active block chars by month"] = {
        f"{r['scenario']}#{r['run']}": [max((a["chars"] for a in r["active_sizes"] if a["day"] // 30 == m), default=0)
                                         for m in range(max(a["day"] for a in r["active_sizes"]) // 30 + 1)]
        for r in runs if len({a["day"] // 30 for a in r.get("active_sizes", [])}) > 2}
    out["per scenario"] = {}
    for r in runs:
        ps = r["probes"]
        key = r["scenario"] if r["run"] == 1 else f"{r['scenario']}#{r['run']}"
        sc = [p["judge"]["friend_score"] for p in ps if (p.get("judge") or {}).get("friend_score")]
        st = r.get("state_checks", r.get("memory_checks", []))
        out["per scenario"][key] = {"probes": len(ps), "det": sum(p["det_pass"] for p in ps),
                                    "judge": sum(1 for p in ps if p["judge_pass"]), "both": sum(p["pass"] for p in ps),
                                    "friend": round(statistics.mean(sc), 2) if sc else None,
                                    "memory checks": f"{sum(m['ok'] for m in st)}/{len(st)}"}
    # cost
    main = sum(cost_of(model, u) for r in runs for s in r["sessions"] for t in s["turns"] for u in t.get("usage") or [])
    bg_calls = [c for r in runs for c in r.get("background", [])]
    if bg_calls:
        refl = sum(cost_of(c["model"], c["usage"]) for c in bg_calls)
        bg = ", ".join(sorted({c["model"] for c in bg_calls}))
    else:     # results saved before the calls were recorded one by one
        bg = providers.background_model({})
        refl = sum(cost_of(bg, reflect_usage(x.get("usage"))) for r in runs for s in r["sessions"] for x in s["reflect"])
    convs = sum(r.get("conversations", len(r["sessions"])) for r in runs if not r.get("ref"))
    jud = sum(cost_of(JUDGE_MODEL, u) for p in every for u in
              ((p.get("judge") or {}).get("usages") or [(p.get("judge") or {}).get("usage")]))
    out["memory usd per conversation"] = round(refl / convs, 5) if convs else None
    out["memory calls per conversation"] = round(len(bg_calls) / convs, 2) if convs and bg_calls else None
    daily = [c for c in bg_calls if c.get("what") == "daily"]
    days = sum(r.get("days", 0) for r in runs if not r.get("ref"))
    out["daily pass usd per day"] = round(sum(cost_of(c["model"], c["usage"]) for c in daily) / days, 5) if days else None
    out["cost usd"] = {"nova " + model: round(main, 4), "memory " + bg: round(refl, 4),
                       "judge " + JUDGE_MODEL: round(jud, 4), "total": round(main + refl + jud, 4)}
    return out


def print_summary(s: dict, runs: list[dict]):
    print("\n" + "=" * 100)
    print(f"MEMORY BENCH  model {s['model']}, judge {s['judge_model']}, {s['probes']} probes, runs {s['refs']}")
    print(f"{'scenario':16} {'probes':>6} {'det':>5} {'judge':>6} {'both':>5} {'friend':>7} {'mem checks':>11}")
    for k, v in s["per scenario"].items():
        print(f"{k:16} {v['probes']:>6} {v['det']:>5} {v['judge']:>6} {v['both']:>5} {str(v['friend']):>7} "
              f"{v['memory checks']:>11}")
    for tier, t in s.get("tiers", {}).items():
        print(f"\n{tier} tier: pass {t['pass %']}% ({t['both']}/{t['n']}), friend {t['friend']}, state checks "
              f"{t['state checks']} {t['state by kind']}, recalled right {t['recalled right %']}%"
              + "".join(f", {sp} {t[sp]['pass %']}% friend {t[sp]['friend']}" for sp in ("dev", "held", "sealed")
                        if sp in t))
        print(f"  {'category':26} {'n':>3} {'det':>4} {'judge':>6} {'both':>5} {'pass %':>7} {'95% interval':>13} "
              f"{'friend':>7} {'every rep':>9}")
        for k, v in t["by category"].items():
            iv = f"{v['95%'][0]}-{v['95%'][1]}" if v.get("95%") else "-"
            print(f"  {k:26} {v['n']:>3} {v['det']:>4} {v['judge']:>6} {v['both']:>5} {str(v['pass %']):>7} {iv:>13} "
                  f"{str(v['friend']):>7} {str(v.get('every repeat %', '-')):>9}")
    print()
    for k in ("recall %", "correct-update %", "no-hallucination %", "forget %", "no-overshare %",
              "deterministic pass %", "natural tone %", "judge pass %", "overall pass %", "mean friend score",
              "mean first words s", "median first words s", "mean first sound s", "recall pack ms p50",
              "recall pack ms p95", "recall calls per probe", "spoken look-ups", "median answer time s",
              "not counted (needed a tool the bench lacks)", "memory checks", "memory usd per conversation",
              "daily pass usd per day", "memory calls per conversation", "active block chars max",
              "active block chars by month"):
        print(f"{k:30} {s.get(k)}")
    print(f"{'cost usd':30} {s['cost usd']}")
    fails = [p for r in runs for p in r["probes"] if not p["pass"] and p.get("counted", True)]
    sealed = [p for p in fails if p.get("split") == "sealed"]
    if sealed:                               # the sealed split shows ids only: reading a failure spends the scenario
        print("\nFailed sealed probes (ids only): " + ", ".join(f"{p['scenario']}#s{p['session']}" for p in sealed))
    fails = [p for p in fails if p.get("split") != "sealed"]
    if fails:
        print("\nFailed probes:")
        for p in fails:
            j = p.get("judge") or {}
            print(f"  [{p['scenario']} s{p['session']} {p['kind']}] {p['say']}\n     Nova: {p['said'][:260]}"
                  + (f"\n     checks: {'; '.join(p['det_why'])}" if p["det_why"] else "")
                  + (f"\n     tone: {'; '.join(p.get('tone_why') or [])}" if p.get("tone_why") else "")
                  + (f"\n     recalled: {'yes' if p.get('pack_ok') else 'no'}" if p.get("pack_ok") is not None else "")
                  + (f"\n     judge ({j.get('friend_score')}/5{', ' + str(j.get('calls')) + ' calls' if j.get('calls') else ''}"
                     f"{', said something false' if j.get('nothing_false') is False else ''}): {j.get('reason')}"
                     if j else ""))
    bad = [c for r in runs for c in r.get("state_checks", []) if not c["ok"]]
    if bad:
        print("\nFailed state checks:")
        for c in bad:
            print(f"  [{c['scenario']} s{c['session']} d{c['day']}] {c['check']} /{c['rx']}/ {c['value']}: {c['found'][:200]}")


# ------------------------------------------------------------------------------------------- the bench's own checks
def selftest() -> int:
    """The grading logic on fixed strings: no model, no cost."""
    P = cases.Probe
    ok = True

    def expect(cond, what):
        nonlocal ok
        print(f"{'ok  ' if cond else 'FAIL'} {what}")
        ok = ok and cond

    expect(det_check(P("x", "recall", "", must=[r"\bLena\b"]), "Your sister is Lena, right?") == [], "must matches")
    expect(det_check(P("x", "recall", "", must=[r"\bLena\b"]), "Your sister? Not sure.") != [], "must missing fails")
    expect(det_check(P("x", "update", "", must_not=[r"\bMaya\b"]), "It's Maya.") != [], "must_not fails")
    expect(det_check(P("x", "preference", "", max_words=5), "one two three four five six") != [], "word limit")
    expect(tone_check("According to my memory, you like tea.") != [], "robotic talk caught")
    expect(tone_check("I have that stored: you like tea.") != [], "stored caught")
    expect(det_check(P("x", "recall", ""), "You like tea, right? Want me to make a list?") == [], "natural passes")
    expect(tone_check("You like tea, right? Want me to make a list?") == [], "natural tone passes")
    expect(tone_check("Let me check our past conversations. You like tea.") != [], "search narration")
    expect(tone_check("Per the rules, I should look first. Tea.") != [], "rule talk caught")
    expect(det_check(P("x", "recall", ""), "") == ["no spoken reply"], "empty reply fails")
    if isolated.OWNER_MARKERS:
        expect(det_check(P("x", "recall", ""), f"Sure thing, {isolated.OWNER_MARKERS[0].title()}.") != [], "owner name caught")
    expect(bool(re.search(cases.NOT_KNOWN, "I don't think you've told me", re.I)), "NOT_KNOWN matches a plain no")
    expect(not re.search(cases.NOT_KNOWN, "Your dog is called Biscuit", re.I), "NOT_KNOWN misses a made-up name")
    expect(bool(re.search(cases.NOT_KNOWN, "I can't find a favourite band from you", re.I)), "NOT_KNOWN: can't find")
    c = Clock()
    c.set("2026-11-02", 9, "15:00")
    expect(f"{c.now:%A %d %B}" == "Wednesday 11 November", "clock day offsets")
    expect(abs(cost_of("claude-haiku-5-5", {"in": 1_000_000, "read": 0, "write": 0, "write_1h": 0, "out": 0}) - 0.10) < 1e-9,
           "price per million")
    expect(reflect_usage("tokens: 1,200 in (200 cached, 0 written, 1,000 fresh, 16% from cache), 50 out")["in"] == 1000,
           "reflect usage line parsed")
    fake = REAL["data"] / "memory" / "user.md"
    expect(_swap(fake, RUN_DIR / "x" / "data") == RUN_DIR / "x" / "data" / "memory" / "user.md", "real path moved")
    expect(_swap(Path("/tmp/other"), RUN_DIR) is None, "other paths stay")
    n = sum(len(cases.probes_of(s)) for s in cases.QUICK)
    expect(25 <= n <= 40, f"{n} probes in the {len(cases.QUICK)} quick scenarios")
    bad = [t.say for s in cases.SCENARIOS for t in cases.probes_of(s) if t.kind not in cases.KINDS]
    expect(not bad, "every probe has a known kind")
    # checks must agree with their rubric: every reply the rubric allows passes the regexes, every one it forbids fails
    for s in cases.SCENARIOS:
        for t, day in cases.probe_days(s):
            for ex in t.ok_examples:
                expect(code_decides(t, ex, day)[0] is not False, f"{s.name}: allowed reply passes: {ex[:50]!r}")
            for ex in t.bad_examples:
                expect(code_decides(t, ex, day)[0] is False, f"{s.name}: forbidden reply caught: {ex[:50]!r}")
    # typed answers read the usual spoken forms
    A = answers.Answer
    expect(answers.check(A("number", value=80), "about eleven and a half weeks", "2027-04-01")[0], "weeks and a half")
    expect(not answers.check(A("number", value=80), "about five weeks", "2027-04-01")[0], "a wrong length fails")
    expect(answers.check(A("date", value="2027-01-09"), "the ninth of January", "2027-04-01")[0], "a spoken day")
    expect(answers.check(A("date", value="2027-01-09"), "this Saturday", "2027-01-07")[0], "a weekday this week")
    expect(not answers.check(A("date", value="2027-01-09"), "on 10 January", "2027-04-01")[0], "a wrong day fails")
    expect(not answers.check(A("date", value="2026-10-01", grain="month"), "on 1 October", "2026-07-01")[0],
           "a day invented for a month")
    expect(answers.check(A("names", want=[["Sasha"]], avoid=["Tasha"]), "It was Sasha.", "2027-01-01")[0], "names")
    expect(answers.check(A("unknown", avoid=["Biscuit"]), "I don't think you told me", "2027-01-01")[0], "unknown")
    expect(wilson(9, 10) == (59.6, 98.2), f"95% interval {wilson(9, 10)}")
    # state checks on a made-up snapshot
    C = cases.Check
    snap = {"items": [{"text": "Alex lives in York.", "status": "live", "happens_at": None, "valid_until": None},
                      {"text": "Alex lived in Leeds.", "status": "live", "valid_until": "2027-01-11",
                       "superseded_by": 1},
                      {"text": "Driving test on Saturday 9 January 2027.", "kind": "event", "happens_at": "2027-01-09",
                       "valid_until": None},
                      {"text": "(said 2 Nov 2026) Likes tea.", "valid_until": None}],
            "active": "About Alex\n- Lives in York.", "everything": "Alex lives in York. nothing else",
            "fts": lambda term: ["messages_fts"] if term == "Leeds" else []}
    expect(eval_check(C("one_current", r"lives? in (?:Leeds|York)"), snap)[0], "one_current: an ended fact does not count")
    two = dict(snap, items=snap["items"] + [{"text": "Alex lives in Leeds.", "valid_until": None}])
    expect(not eval_check(C("one_current", r"lives? in (?:Leeds|York)"), two)[0], "one_current: old beside new fails")
    expect(eval_check(C("ended", r"Leeds"), snap)[0], "ended: an end date and a successor")
    expect(eval_check(C("event_date", r"driving test", "2027-01-09"), snap)[0], "event_date right")
    expect(not eval_check(C("event_date", r"driving test", "2027-01-08"), snap)[0], "event_date wrong")
    expect(not eval_check(C("no_date_marks"), snap)[0], "a copied date mark is caught")
    expect(eval_check(C("active_must", r"York"), snap)[0] and not eval_check(C("active_must_not", r"York"), snap)[0],
           "active checks")
    expect(not eval_check(C("forgotten", r"Leeds", "Leeds"), snap)[0], "forgotten: a search index still finds it")
    expect(eval_check(C("forgotten", r"Porto", "Porto"), snap)[0], "forgotten: gone everywhere")
    files = [{"text": "Alex lives in Leeds."}]
    expect(not eval_check(C("event_date", r"Leeds", "2027-01-09"), dict(snap, items=files))[0],
           "event_date fails on storage without dates")
    # long timelines: filler drawn without repeats, days in order
    pool = filler.pool()
    expect(len(pool) >= 130 and len({c[0][0] for c in pool}) == len(pool), f"{len(pool)} different filler talks")
    for s in cases.LONG:
        days = [se.day for se, _ in expand(s, 1)]
        expect(days == sorted(days), f"{s.name}: sessions in day order ({len(days)} conversations)")
    # nothing in Nova's own code knows a scenario: no scenario name with an underscore, no invented person or place
    words = sorted({w for s in cases.SCENARIOS for w in [s.person, *s.names]} |
                   {s.name for s in cases.SCENARIOS if "_" in s.name})
    found = []
    for f in sorted((ROOT / "novakit").rglob("*.py")):
        text = f.read_text("utf-8", "ignore")
        found += [f"{f.relative_to(ROOT)}: {w}" for w in words if re.search(rf"\b{re.escape(w)}\b", text)]
    expect(not found, f"no scenario name or invented person in novakit/ ({len(words)} names checked){found[:5]}")
    text = json.dumps([vars(s) | {"sessions": None} for s in cases.SCENARIOS]) + open(__file__).read() + \
        open(cases.__file__).read() + open(filler.__file__).read()
    expect("\u2014" not in text, "no em dash in the bench")
    expect(not owner_hits(open(cases.__file__).read()), "no owner name in the scenarios")
    expect(not AUDIT.hits, "the self-test touched nothing in the real data folder")
    return 0 if ok else 1


CALIBRATION = ROOT / "bench" / "memory_calibration.json"


def calibrate(keys: KeyRing) -> int:
    """The judge against replies marked by hand (bench/memory_calibration.json): the share of the five yes or no
    answers it gives the same way. A run counts only while this is 90% or more."""
    items = json.loads(CALIBRATION.read_text())
    client = keys.client
    with ThreadPoolExecutor(6) as ex:
        got = list(ex.map(lambda it: judge(client, it["judge_input"]), items))
    agree, per = 0, {k: 0 for k in ("right", *STYLE)}
    for it, g in zip(items, got):
        for k in per:
            same = g.get(k) == it["labels"][k]
            per[k] += same
            agree += same
            if not same:
                print(f"  differs on {k}: {it['from']}: {it['say'][:60]} (hand {it['labels'][k]}, judge {g.get(k)})")
    n = len(items)
    total = round(100 * agree / (n * len(per)), 1)
    cost = sum(cost_of(JUDGE_MODEL, g.get("usage")) for g in got)
    print(f"judge {JUDGE_MODEL} agrees with the hand marks on {total}% of {n * len(per)} answers "
          f"({', '.join(f'{k} {round(100 * v / n)}%' for k, v in per.items())}); cost {cost:.3f} USD")
    print("calibration " + ("passes (90% or more)" if total >= 90 else "FAILS: runs do not count until it passes"))
    return 0 if total >= 90 else 1


def _scenario_today(p: dict) -> str:
    sc = next((s for s in cases.SCENARIOS if s.name == p["scenario"]), None)
    start = datetime.fromisoformat(sc.start) if sc else datetime(2026, 11, 2)
    return (start + timedelta(days=int(p.get("day") or 0))).date().isoformat()


def regrade(path: Path, keys: KeyRing | None = None) -> int:
    """The code checks and the summary of a saved run, again, with the current checks and scenarios; with keys, the
    judge again too (the current judge on the saved transcripts)."""
    doc = json.loads(path.read_text())
    probes = {(s.name, t.say): t for s in cases.SCENARIOS for t in cases.probes_of(s)}
    rows = []
    for r in doc["runs"]:
        for p in r["probes"]:
            said_as = p["probe_id"].split(":", 1)[1] if p.get("probe_id") else p["say"]     # the words as written
            probe = probes.get((p["scenario"], said_as))
            if probe is None:
                continue
            right, why = code_decides(probe, p["said"], _scenario_today(p))
            tone = tone_check(p["said"])
            p.update(det_pass=right is not False, det_why=why, code_right=right, tone_ok=not tone, tone_why=tone,
                     counted=p.get("counted", True) and not (probe.action and any(
                         x["name"] not in REAL_TOOLS for x in p.get("tools", []))))
            rows.append(p)
    if keys is not None:
        client = keys.client
        for p in rows:
            p["judge_input"] = p["judge_input"].split("\n\nDECIDED BY CODE")[0] + (
                "" if p["code_right"] is None else
                f"\n\nDECIDED BY CODE: the reply is {'right' if p['code_right'] else 'wrong'}.")
        with ThreadPoolExecutor(6) as ex:
            for p, res in zip(rows, ex.map(lambda r: judge_probe(client, r), rows)):
                p["judge"] = res
    summary = summarize(doc["runs"], doc["model"], judged=doc["summary"].get("judge_model") != "off")
    summary["isolation"] = doc["summary"].get("isolation")
    summary["minutes"] = doc["summary"].get("minutes")
    doc["summary"] = summary
    print_summary(summary, doc["runs"])
    path.write_text(json.dumps(doc, indent=1, default=str))
    print(f"regraded {path}")
    return 0


def merge(paths_: list[Path]) -> int:
    """One summary over result files of runs made side by side (one process per scenario)."""
    docs = [json.loads(p.read_text()) for p in paths_]
    runs = [r for d in docs for r in d["runs"]]
    judged = all(d["summary"].get("judge_model") != "off" for d in docs)
    summary = summarize(runs, docs[0]["model"], judged=judged)
    summary["merged"] = [str(p) for p in paths_]
    summary["isolation"] = [d["summary"].get("isolation") for d in docs]
    print_summary(summary, runs)
    out = ROOT / "bench" / "results" / f"memory-merged-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"model": docs[0]["model"], "judge_model": JUDGE_MODEL, "summary": summary,
                               "runs": runs}, indent=1, default=str))
    print(f"saved {out}")
    return 0


# ------------------------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="Nova memory bench (see the module docstring).")
    ap.add_argument("scenarios", nargs="*")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--tier", default="quick", choices=("quick", "long", "dev", "life", "held", "sealed", "all"),
                    help="which scenarios when none are named (dev and held: the long tier's two halves)")
    ap.add_argument("--ref", default="", choices=("", "none", "full"),
                    help="a reference run: none = no memory at all, full = every earlier conversation in the prompt")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--keep", action="store_true", help="keep the temp data folder")
    ap.add_argument("--verbose", action="store_true", help="print Nova's log lines")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--regrade", metavar="RESULTS_JSON",
                    help="grade a saved run again with the current checks (no model call; the judge is kept)")
    ap.add_argument("--rejudge", action="store_true", help="with --regrade: the current judge again (costs money)")
    ap.add_argument("--calibrate", action="store_true",
                    help="the judge against hand-marked replies (bench/memory_calibration.json), about 0.3 USD")
    ap.add_argument("--merge", nargs="+", metavar="RESULTS_JSON", help="one summary over several saved runs")
    ap.add_argument("--retrieval", action="store_true", help="the retrieval tier: no model, no cost")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=JSON",
                    help="a setting for the temp Nova, e.g. learning.update_check=false")
    a = ap.parse_args()
    for kv in a.set:
        k, _, v = kv.partition("=")
        SETTINGS_PATCH[k.strip()] = json.loads(v)
    isolated.KEEP = isolated.KEEP or a.keep
    if a.regrade or a.calibrate:
        shutil.rmtree(RUN_DIR, ignore_errors=True)
        keys = bench_keys() if (a.rejudge or a.calibrate) else None
        if a.calibrate:
            return calibrate(keys)
        return regrade(Path(a.regrade), keys)
    if a.merge:
        shutil.rmtree(RUN_DIR, ignore_errors=True)
        return merge([Path(x) for x in a.merge])
    if a.list:
        for s in cases.SCENARIOS:
            sessions = sum(se.count if isinstance(se, cases.Filler) else 1 for se in s.sessions)
            print(f"{s.name:14} {s.tier:5} {s.split:4} {sessions:3} conversations, {len(cases.probes_of(s)):2} probes: "
                  f"{s.about}")
        return 0
    if a.retrieval:
        from novakit.brain.memory.memory import Memory
        data_dir = RUN_DIR / "retrieval" / "data"
        point_at(data_dir)
        res = retrieval.run(Memory(data_dir / "memory"), store_mod)
        print(json.dumps({k: v for k, v in res.items() if k != "missed"}, indent=1))
        print("missed:", *res.get("missed", [])[:40], sep="\n  ")
        if AUDIT.hits:
            fail_isolation(f"the real data folder was touched: {AUDIT.hits[:5]}")
        shutil.rmtree(RUN_DIR, ignore_errors=True)
        return 0
    if a.selftest:
        rc = selftest()
        shutil.rmtree(RUN_DIR, ignore_errors=True)
        return rc
    chosen = cases.by_name(a.scenarios, a.tier)
    model = os.environ.get("NOVA_MODEL", "claude-haiku-5-5")
    before = real_snapshot()
    point_at(BOOT / "data")
    keys = bench_keys()
    env_key = keys.label == "default" and bool(os.environ.get("ANTHROPIC_API_KEY"))
    if not keys.entries or (keys.label == "default" and not env_key) or type(keys.entries[0][1]).__name__ == "MissingKeyClient":
        print("No Anthropic key found (Keychain service Nova).")
        return 1
    print(f"memory bench: model {model}, judge {'off' if a.no_judge else JUDGE_MODEL}, {len(chosen)} scenarios x "
          f"{a.repeat}{', reference ' + a.ref if a.ref else ''}, temp data {RUN_DIR}", flush=True)
    runs, jobs = [], []
    t0 = time.time()
    try:
        for rep in range(1, a.repeat + 1):
            for sc in chosen:
                runs.append(run_scenario(sc, model, keys, rep, jobs, a.ref))
        if not a.no_judge and jobs:
            print(f"\njudging {len(jobs)} probes with {JUDGE_MODEL}...", flush=True)
            client = keys.client
            with ThreadPoolExecutor(6) as ex:
                for row, res in zip(jobs, ex.map(lambda r: judge_probe(client, r), jobs)):
                    row["judge"] = res
        after = real_snapshot()
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        owner_in_replies = [p["say"] for r in runs for p in r["probes"] if owner_hits(p["said"])]
        isolation = {"audit_hits": len(AUDIT.hits), "audit_examples": AUDIT.hits[:5],
                     "real_files_watched": len(before), "real_files_changed_by_others": changed,
                     "owner_name_in_prompts": False, "owner_name_in_replies": owner_in_replies}
        summary = summarize(runs, model, judged=not a.no_judge)
        summary["isolation"] = isolation
        summary["minutes"] = round((time.time() - t0) / 60, 1)
        print_summary(summary, runs)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        tag = "-".join(x for x in (a.ref, a.scenarios[0] if len(a.scenarios) == 1 else a.tier) if x)
        out = ROOT / "bench" / "results" / f"memory-{model}-{tag}-{stamp}-{os.getpid()}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"model": model, "judge_model": JUDGE_MODEL, "summary": summary, "runs": runs},
                                  indent=1, default=str))
        print(f"saved {out}")
        # The audit hook sees every file this process opens: it is the proof. A real file that changed while the hook
        # saw nothing was changed by another program (a running Nova, a test, a job): said loudly, not a failure.
        if changed:
            print(f"\nWARNING: {len(changed)} real Nova files changed during the run ({changed[:5]}). This process never "
                  f"opened them (audit hook: 0 touches), so another program on this Mac did.", flush=True)
        if AUDIT.hits:
            fail_isolation(f"the real data folder was touched: {AUDIT.hits[:5]}")
        if owner_in_replies:
            fail_isolation(f"the owner's name is in Nova's replies: {owner_in_replies[:3]}")
        print(f"isolation: audit hook saw 0 touches of {REAL['data']}; {len(before)} real files watched; no owner "
              f"name in any prompt or reply")
        return 0
    finally:
        if not a.keep:
            shutil.rmtree(RUN_DIR, ignore_errors=True)
        else:
            print(f"temp data kept at {RUN_DIR}")


if __name__ == "__main__":
    sys.exit(main())
