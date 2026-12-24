"""Nova's learning loop: after a conversation ends, look back at it and learn.

One model call with a structured (JSON schema) answer gives: a title and short summary for the history view, memory
items (new ones, or how they relate to known ones: refine, change, correct), the known items that came up again, what
the person asked to forget, and optionally a skill to create or improve. Code checks every item (it must cite a line
the person said, dates must parse, a target must be one that was shown) before saving it. When a new item is of the
same kind and about the same entity as a current one, one small second call asks only whether it replaces it.

Portions adapted from Hermes Agent, Copyright (c) 2025 Nous Research, MIT License
(agent/background_review.py): the combined memory and skill review prompt, the grounding rule,
the "do not capture" list, read-before-write for skill updates, and limits on unattended
destructive memory edits.
"""
from __future__ import annotations

import calendar
import json
import re
import logging
from datetime import date, datetime
from typing import Any, Callable

from novakit.core import store as store_mod
from novakit.core import user as user_profile
from novakit.brain.memory.memory import KINDS, ENTITY_TYPES, PRECISIONS, ROLES, Memory, scan_text, strip_date_mark
from novakit.brain.memory.skills import Skills, normalize_name
from novakit import settings as settings_mod
from novakit.brain.providers import wire

log = logging.getLogger("nova.reflect")

DEFAULT_MODEL = "claude-haiku-5-5"      # without settings; with them, settings.background_model()
MAX_TOKENS = 8000
MAX_TRANSCRIPT_CHARS = 60_000
MAX_ITEMS = 12
MAX_REWRITES = 5              # change or correct per conversation; every change is logged anyway
KNOWN_SHOWN = 40
MAX_ATTEMPTS = 3

ABOUT_SCHEMA: dict = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "type": {"type": "string", "enum": [t for t in ENTITY_TYPES if t != "self"]},
            "relation_to_user": {"type": "string", "description": "Short, e.g. sister, manager, gym. Empty if none."},
            "role": {"type": "string", "enum": list(ROLES)},
        },
        "required": ["name", "type", "relation_to_user", "role"],
        "additionalProperties": False,
    },
}

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "3 to 8 words naming what the conversation was about."},
        "summary": {"type": "string", "description": "2 or 3 plain sentences: what was asked, done and decided, and anything left open."},
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "relation": {"type": "string", "enum": ["add", "refine", "change", "correct"]},
                    "target_id": {"type": "integer", "description": "The id of the KNOWN ITEM it relates to; 0 for add."},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "text": {"type": "string", "description": "One or two full sentences, names spelled out, dates absolute."},
                    "cues": {"type": "string", "description": "5 to 10 other words that may be said later when this matters."},
                    "about": ABOUT_SCHEMA,
                    "importance": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
                    "private": {"type": "boolean", "description": "Told in confidence, or about their health, money "
                                "or intimate life as they spoke of it."},
                    "happens_at": {"type": "string", "description": "ISO date or date and time for an event, else empty."},
                    "ends_at": {"type": "string", "description": "The last day (ISO) of an event over several days, "
                                                                "such as a trip; else empty."},
                    "date_from": {"type": "string", "description": "The person's own words that give its time, "
                                  "copied from their line (\"next Friday\", \"on the 3rd\", \"last month\"); "
                                  "empty when they gave none."},
                    "precision": {"type": "string", "enum": ["", *PRECISIONS]},
                    "valid_from": {"type": "string", "description": "ISO date it became true, if said; else empty."},
                    "said_in": {"type": "array", "items": {"type": "integer"},
                                "description": "Ids of the lines it comes from."},
                },
                "required": ["relation", "target_id", "kind", "text", "cues", "about", "importance", "private",
                             "happens_at", "ends_at",
                             "date_from", "precision", "valid_from", "said_in"],
                "additionalProperties": False,
            },
        },
        "came_up": {"type": "array", "items": {"type": "integer"},
                    "description": "Ids of KNOWN ITEMS that were part of this conversation."},
        "follow_ups": {
            "type": "array",
            "description": "For each KNOWN ITEM marked to_ask: asked if Nova asked about it, closed if the person told "
                           "how it went. Leave out the ones neither happened to.",
            "items": {"type": "object",
                      "properties": {"id": {"type": "integer"}, "state": {"type": "string", "enum": ["asked", "closed"]}},
                      "required": ["id", "state"], "additionalProperties": False},
        },
        "forgotten": {
            "type": "array",
            "description": "What the person asked in this conversation to forget. Empty when nothing.",
            "items": {
                "type": "object",
                "properties": {
                    "what": {"type": "string", "description": "What they asked to forget, in a few words."},
                    "ids": {"type": "array", "items": {"type": "integer"},
                            "description": "Ids of the KNOWN ITEMS it covers."},
                    "words": {"type": "array", "items": {"type": "string"},
                              "description": "Words found only in what is to be forgotten, such as the name of "
                                             "someone to forget entirely; never the name of someone or something "
                                             "that stays. Lines of past conversations holding them are wiped."},
                    "earlier": {
                        "type": "array",
                        "description": "Each EARLIER CONVERSATION shown that mentions it, rewritten without it.",
                        "items": {
                            "type": "object",
                            "properties": {"session_id": {"type": "integer"}, "title": {"type": "string"},
                                           "summary": {"type": "string"}},
                            "required": ["session_id", "title", "summary"],
                            "additionalProperties": False,
                        },
                    },
                    "said_in": {"type": "array", "items": {"type": "integer"},
                                "description": "Ids of the lines of this conversation that speak of it, the request "
                                               "to forget and the answer to it included. They are wiped."},
                    "kept": {
                        "type": "array",
                        "description": "Each KNOWN ITEM that stays but also mentions it, rewritten without it.",
                        "items": {"type": "object",
                                  "properties": {"id": {"type": "integer"}, "text": {"type": "string"}},
                                  "required": ["id", "text"], "additionalProperties": False},
                    },
                },
                "required": ["what", "ids", "words", "said_in", "earlier", "kept"],
                "additionalProperties": False,
            },
        },
        "skill": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["none", "create", "update"]},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["action", "name", "description", "body"],
            "additionalProperties": False,
        },
    },
    "required": ["title", "summary", "memories", "came_up", "follow_ups", "forgotten", "skill"],
    "additionalProperties": False,
}

# How the model writes cue words, the words that let an item be found later by a question that does not share its
# words. Also used by the bench's retrieval fixture (bench/memory_retrieval_build.py), so it measures these very cues.
CUE_RULE = ("cues: words {user} might use later when this should come to mind and that are not already in it: "
            "other ways to say it, the wider topic it belongs to, and two or three short everyday questions it "
            "answers, as {user} would ask them, without the names already in it.")

REFLECT_PROMPT = """\
You are the learning loop of Nova, {user}'s personal voice assistant on their Mac. A conversation \
between {user} and Nova just ended. Review it and return: a title, a short summary, memory items, \
the known items that came up, what {user} asked to forget, and at most one skill to create or update.

TITLE AND SUMMARY. The title names what the conversation was about. The summary says in two or three plain \
sentences what was asked, said, done and decided, and anything left open, with absolute dates for anything planned. \
Leave out anything {user} asked to forget.

MEMORY. You keep what a close friend would keep from this conversation. Saving is cheap: an item that never \
matters again fades by itself. So save every concrete thing {user} said about themselves, the people, places and \
things in their life, what happened, what is planned, how they feel about it, what they like, want or think, and how \
their tools are to be used. Do not save: what Nova said or guessed, anything from a mail, page or screen that {user} \
did not say themselves, task progress, secrets, or anything {user} asked to forget (not even that they asked). Never \
infer traits, mood or preferences from the topic or tone. A standing preference is one {user} stated as general; a \
one-off request is not a preference.
Each item is one or two full sentences that still make sense alone in a year: names spelled out, no "he" or \
"tomorrow". A passing state (busy this week, still unpacking, has a cold) is an item of its own, never part of a \
lasting fact. Keep to what was said: no unit, currency, number, place or detail {user} did not give. Give said_in: the \
ids of the lines it comes from.
Dates: every line of the conversation starts with its id and its day and time. When {user} gave a time ("next \
Friday", "in ten days", "last night", "in March", "a month ago", "the 26th"), copy their words into date_from and \
count the date from the line that said them: happens_at for an event (and ends_at for one over several days), \
valid_from for when something became true, with precision (day, or month when only the month was said). A date with \
parts left out is the next such day after the line for what is coming, the last one before it for what is past; when \
they corrected themselves, the one they settled on. A length of time ("two days", "six years") is not a date. When \
they gave no time, leave date_from and every date empty: code keeps the day it was said. A change (a move, a new job, \
a new phone) is one item, the change, with valid_from when it happened if they said; not also an event of it. No text \
carries a date, a weekday or a word for when ("today", "next week", "upcoming", "as of"): code keeps every date and \
shows where each item stands in time. An event's text says what it is; how {user} feels about a coming event goes in \
that event's text, not in an item of its own.
Kinds: fact (true about them or their world), preference (how they want things in general), opinion (what they \
think or feel about something), event (happened or will happen, with its date), procedure (one sentence on how a tool, \
account or service is to be used, or on working with {user}; a procedure with steps is a skill). about: the people, \
places, projects and things it is about, by name (not {user} themselves); someone's role at a place or in a group (a \
manager, a coworker, a teammate) is also about that place or group, so it ends with it. """ + CUE_RULE + """ importance from 1 to 5: how much a close friend would be \
expected to still know this in a year. 1 a passing detail, 3 good to know, 5 part of who they are or a turning point. \
How they spoke about it counts. private: true when {user} told it in confidence, or it is about their health, \
money or intimate life as they spoke of it; such things are never said in front of others.
For each item, look at KNOWN ITEMS first. If it is already there and nothing is new, do not write it: list its id \
under came_up. If it adds detail to a known item: refine, with the full new text. If things changed in the world or \
{user} changed their mind (moved, new job, a plan moved, a new opinion), the known item is no longer true: change, \
with its id, and valid_from the day it changed if said. If the known item was wrong (misheard, mistaken): correct, \
with its id. Only when no known item is about the same thing: add. The text of a change or correction says only what \
is true now, never what the known item said (code keeps the old one and its dates). For a known item marked to_ask \
(an event that has happened): under follow_ups report asked if Nova asked about it, closed if {user} told how it \
went, and save how it went as its own item. List under came_up every known item that was part \
of this conversation.
If {user} asked to forget something: save nothing about it, leave it and the request out of the title and summary, \
and under forgotten say what it was, the ids of the known items it covers, the names or words that pick it out, the \
lines of this conversation that speak of it (the request too), for \
each known item that stays but also mentions it its text without it, and for each EARLIER CONVERSATION shown that \
mentions it, a new title and summary without it.

SKILLS. A skill is how to do a class of task for {user}: the steps in order, the tools and apps that \
worked, their preferences for the result, and pitfalls (each a rule plus a short reason). Act when: \
{User} corrected how a task was done (update the skill that governs it, or create one); a multi-step \
task was worked out that will likely recur; or a skill that was used turned out wrong or incomplete. \
Prefer updating a skill shown in full below over creating a new one. You may update only skills \
whose full text is shown below; to update, return the complete new body. Name new skills by the \
class of task (lowercase-with-hyphens), never by today's specifics. Description: "Use when \
<trigger>. <what it does>." under 200 characters. Body without front matter. Do NOT capture: \
one-off tasks, failures caused by setup (missing app, signed out, no key), claims that a tool \
"does not work", errors that resolved themselves, or approaches that never actually worked. If \
nothing qualifies, set skill.action to "none" with empty strings.

Never use the em dash character in anything you write."""


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 3] + "..."


def _stamp(ts: str) -> str:
    """A message time as the transcript shows it: "Mon 2 Nov 2026 19:40"."""
    try:
        d = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return (ts or "")[:16].replace("T", " ")
    return f"{d:%a} {d.day} {d:%b %Y %H:%M}"


def _transcript(messages: list[dict]) -> str:
    """The conversation, each line with its message id and its day and time, so relative times can be resolved from
    the line that said them."""
    lines = []
    for m in messages:
        role, text = m["role"], m.get("text") or ""
        head = f"[{m.get('id', '')}] {_stamp(m.get('ts') or '')}"
        if role == "user":
            lines.append(f"{head} {user_profile.fill('{User}')}: {_clip(text, 3000)}")
        elif role == "nova":
            lines.append(f"{head} Nova: {_clip(text, 3000)}")
        elif role == "tool":
            meta = m.get("meta") or {}
            name = meta.get("tool") or meta.get("name") or "tool"
            lines.append(f"{head} (tool {name}) {_clip(text, 400)}")
        else:
            lines.append(f"{head} (event) {_clip(text, 400)}")
    out = "\n".join(lines)
    if len(out) > MAX_TRANSCRIPT_CHARS:
        keep = MAX_TRANSCRIPT_CHARS
        out = out[: keep // 4] + "\n... (middle of the conversation omitted) ...\n" + out[-(keep * 3 // 4):]
    return out


def _skills_in_play(messages: list[dict], skills: Skills) -> dict[str, str]:
    """Full text of skills that were loaded, saved or named in the conversation (read-before-write)."""
    names = {s["name"] for s in skills.index()}
    used: list[str] = []
    for m in messages:
        meta = m.get("meta") or {}
        tool = meta.get("tool") or meta.get("name")
        arg = (meta.get("input") or {}).get("name") if isinstance(meta.get("input"), dict) else None
        if tool in ("use_skill", "save_skill", "improve_skill") and arg:
            used.append(normalize_name(arg))
        text = (m.get("text") or "").lower()
        used.extend(n for n in names if n in text)
    out = {}
    for n in dict.fromkeys(used):
        if n in names and len(out) < 4:
            text = skills.read(n)
            if text:
                out[n] = text
    return out


def _record(it: dict) -> str:
    """A known item as the learning step sees it: its dates are fields, never part of the text (shown a date mark in
    the text, the model copies it into what it writes)."""
    rec = {"id": it["id"], "kind": it["kind"], "text": it["text"],
           "since": (it.get("valid_from") or it.get("created_at") or "")[:10]}
    if it.get("happens_at"):
        rec["when"] = it["happens_at"]
    if it.get("ends_at"):
        rec["until_day"] = it["ends_at"]
    if it.get("valid_until"):
        rec["until"] = it["valid_until"][:10]
    if it.get("follow_up") == "open" and (it.get("ends_at") or it.get("happens_at") or "9")[:10] < store_mod.now_iso()[:10]:
        rec["to_ask"] = True
    names = [a["name"] for a in it.get("about") or [] if a["type"] != "self"]
    if names:
        rec["about"] = names
    return json.dumps(rec, ensure_ascii=False)


EARLIER_SHOWN = 8


def _earlier(store, sid: int, messages: list[dict]) -> list[dict]:
    """Earlier conversations the learning step may rewrite when something is to be forgotten: the latest few and the
    ones whose words match what was said now."""
    try:
        here = store.lineage_root(sid)
        seen, out = set(), []
        said = " ".join(m.get("text") or "" for m in messages if m["role"] == "user")[:400]
        found = [store.get_session(h["session_id"]) for h in store.search(said, limit=5, skip=sid)] if said else []
        for s in store.recent_sessions(5 + 8) + found:
            if not s or s["id"] in seen or store.lineage_root(s["id"]) == here or not (s.get("summary") or s.get("title")):
                continue
            seen.add(s["id"])
            out.append(s)
        return out[:EARLIER_SHOWN]
    except Exception:
        return []


def _fallback_title(messages: list[dict]) -> str:
    first = next((m["text"] for m in messages if m["role"] == "user" and (m.get("text") or "").strip()), "")
    return _clip(" ".join(first.split()), 60) or "Short conversation"


_APPLIED_PREFIXES = ("Saved", "Updated", "Removed", "Improved")


def reflect(store, memory: Memory, skills: Skills, client_factory: Callable[[], Any], session_id: int,
            settings=None, model: str | None = None) -> dict:
    """Learn from one finished conversation. Never raises; returns what changed."""
    result: dict[str, Any] = {"ok": False, "session_id": session_id, "title": None, "summary": None,
                              "memory": [], "added": [], "skill": None}
    try:
        messages = store.session_messages(session_id)
    except Exception as e:
        result["error"] = f"could not read the conversation: {e}"
        return result
    cfg = settings.get() if settings is not None else {}
    if not model and cfg:
        model = settings_mod.background_model(cfg)
    model = model or DEFAULT_MODEL
    min_user = int((cfg.get("learning") or {}).get("min_user_messages", 1))
    if cfg and not (cfg.get("learning") or {}).get("reflect_after_sessions", True):
        min_user = 10 ** 9  # learning turned off: keep titles, skip the Claude call

    user_turns = sum(1 for m in messages if m["role"] == "user" and (m.get("text") or "").strip())
    if user_turns < max(1, min_user):
        title = _fallback_title(messages) if messages else "Empty conversation"
        store.end_session(session_id, title=title)
        store.mark_reflected(session_id)
        result.update(ok=True, title=title, skipped="too short to learn from")
        return result

    in_play = _skills_in_play(messages, skills)
    index = "\n".join(f"- {s['name']}: {s['description']}" for s in skills.index()) or "(none yet)"
    shown = "\n\n".join(f"=== skill '{n}' (full text) ===\n{t}" for n, t in in_play.items()) or "(none)"
    earlier = _earlier(store, session_id, messages)
    when = _stamp(messages[0].get("ts") or "") if messages else ""
    known = memory.related(" ".join(m.get("text") or "" for m in messages if m["role"] in ("user", "nova")),
                           KNOWN_SHOWN)
    prompt = (f"THE CONVERSATION STARTED {when}\n\n"
              "KNOWN ITEMS (what Nova already knows that may bear on this; \"until\" marks one no longer true)\n"
              + ("\n".join(_record(k) for k in known) or "(none)") + "\n\n"
              "EARLIER CONVERSATIONS (title and summary; rewrite one only under forgotten)\n"
              + ("\n".join(json.dumps({"session_id": e["id"], "day": _stamp(e["started_at"])[:15], "title": e["title"],
                                       "summary": e["summary"]}, ensure_ascii=False) for e in earlier) or "(none)")
              + "\n\n"
              f"ALL SKILLS (names and descriptions)\n{index}\n\n"
              f"SKILLS SHOWN IN FULL (the only ones you may update)\n{shown}\n\n"
              f"STANDING RULES {user_profile.name().upper()} SET\n" + ("\n".join(f"- {r}" for r in cfg.get("rules", [])) or "(none)") +
              f"\n\nTHE CONVERSATION\n{_transcript(messages)}")

    attempts_key = f"reflect_attempts:{session_id}"
    try:
        client = client_factory()
        resp = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=user_profile.fill(REFLECT_PROMPT),
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
    except Exception as e:  # network, auth, rate limit: try again next time, up to MAX_ATTEMPTS
        return _failed(store, session_id, messages, result, attempts_key, f"{type(e).__name__}")

    result["usage"] = wire.usage_line(getattr(resp, "usage", None))
    stop = getattr(resp, "stop_reason", None)
    if stop == "refusal":
        store.end_session(session_id, title=_fallback_title(messages))
        store.mark_reflected(session_id)
        result["error"] = "the model declined to review this conversation"
        return result
    if stop not in ("end_turn", "stop_sequence"):
        return _failed(store, session_id, messages, result, attempts_key, f"stopped early ({stop})")
    text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), "")
    try:
        data = wire.loads_json(text)
    except ValueError:
        return _failed(store, session_id, messages, result, attempts_key, "the answer was not valid JSON")

    title = _clip(" ".join(str(data.get("title") or "").split()), 80) or _fallback_title(messages)
    summary = _clip(str(data.get("summary") or "").strip(), 800)
    store.end_session(session_id, title=title, summary=summary)
    result.update(title=title, summary=summary)

    shown = {k["id"] for k in known}
    _apply_items(memory, data, messages, shown, session_id, result)
    try:
        memory.came_up([i for i in data.get("came_up") or [] if i in shown])
        for f in data.get("follow_ups") or []:
            if f.get("id") in shown:
                memory.set_follow_up(int(f["id"]), f.get("state") or "")
    except Exception as e:
        log.warning("came_up or follow_ups failed: %s", e)
    if (result["added"] or result.get("changed")) and (cfg.get("learning") or {}).get("update_check", True):
        said = {o["id"]: o.get("said") or [] for o in result["memory"] if o.get("id")}
        text_of = {m["id"]: m.get("text") or "" for m in messages if m["role"] == "user"}
        lines = {mid: [text_of[i] for i in ids if i in text_of] for mid, ids in said.items()}
        result["update_check"] = update_check(memory, result["added"], client, model, result.get("changed"), lines)

    earlier_ids = {e["id"] for e in earlier}
    result["forgotten"] = []
    for f in (data.get("forgotten") or [])[:5]:
        words = [str(w) for w in f.get("words") or []][:8]
        ids = [i for i in f.get("ids") or [] if i in shown]
        if words:      # an id must be about what the words pick out: forgetting the wrong thing cannot be undone
            ids = [i for i in ids if i in set(memory.holding(words))]
        gone = memory.forget(ids, source="reflect", words=words, sessions=[session_id])
        store.wipe_messages([i for i in f.get("said_in") or [] if i in {m["id"] for m in messages}])
        kept = [int(k["id"]) for k in (f.get("kept") or [])[:8] if int(k.get("id") or 0) in shown
                and int(k["id"]) not in ids and memory.scrub(int(k["id"]), k.get("text") or "", words)]
        rewritten = []
        for e in (f.get("earlier") or [])[:EARLIER_SHOWN]:
            esid = int(e.get("session_id") or 0)
            if esid in earlier_ids and esid != session_id:
                store.end_session(esid, title=_clip(" ".join(str(e.get("title") or "").split()), 80) or "Conversation",
                                  summary=_clip(str(e.get("summary") or "").strip(), 800))
                rewritten.append(esid)
        result["forgotten"].append({"what": str(f.get("what") or "")[:200], "items": gone, "words": words,
                                    "kept": kept, "rewritten": rewritten})
    if result["forgotten"]:
        # a conversation that asked to forget keeps no summary: even one that leaves the thing out would tell of the
        # request, and a summary is what later conversations see of it
        store.end_session(session_id, title="Conversation", summary="")

    sk = data.get("skill") or {}
    action = sk.get("action", "none")
    if action in ("create", "update") and (sk.get("name") or "").strip():
        name = normalize_name(sk["name"])
        if action == "update" and name not in in_play:
            msg = f"skipped: '{name}' was not shown in full, so it was not updated"
        elif action == "create" and skills.exists(name) and name not in in_play:
            msg = f"skipped: a skill named '{name}' already exists"
        else:
            msg = skills.save(name, sk.get("description", ""), sk.get("body", ""), source="reflect")
        result["skill"] = {"action": action, "name": name, "applied": msg.startswith(_APPLIED_PREFIXES),
                           "result": msg}

    store.mark_reflected(session_id)
    try:
        store.set_state(attempts_key, None)
    except Exception:
        pass
    result["ok"] = True
    return result


def _apply_items(memory: Memory, data: dict, messages: list[dict], shown: set[int], sid: int, result: dict) -> None:
    """Saves the items the model returned, after the structural checks; each outcome goes into result["memory"]."""
    said_by_user = {m["id"] for m in messages if m["role"] == "user"}
    all_ids = {m["id"] for m in messages}
    rewrites = 0
    for it in (data.get("memories") or [])[:MAX_ITEMS]:
        text = strip_date_mark(str(it.get("text") or ""))
        rel, target = it.get("relation") or "add", int(it.get("target_id") or 0)
        kind = it.get("kind") if it.get("kind") in KINDS else "fact"
        said = [i for i in it.get("said_in") or [] if i in all_ids]
        out = {"relation": rel, "target_id": target, "kind": kind, "text": text, "applied": False}
        result["memory"].append(out)
        if not text:
            out["result"] = "skipped: empty"
            continue
        if not said or (kind != "procedure" and not set(said) & said_by_user):
            out["result"] = "skipped: it cites no line the person said"
            continue
        if why := scan_text(text):
            out["result"] = why
            continue
        if rel != "add" and target not in shown:
            rel = out["relation"] = "add"
        if rel in ("change", "correct"):
            if rewrites >= MAX_REWRITES:
                out["result"] = "skipped: too many changes at once"
                continue
            rewrites += 1
        about = [{"name": a.get("name"), "type": a.get("type"), "relation": a.get("relation_to_user") or "",
                  "role": a.get("role")} for a in it.get("about") or [] if (a.get("name") or "").strip()]
        fields = {"kind": kind, "about": [{"type": "self"}, *about], "importance": int(it.get("importance") or 2),
                  "private": bool(it.get("private")),
                  "happens_at": it.get("happens_at") or "", "ends_at": it.get("ends_at") or "", "cues": it.get("cues") or "",
                  "precision": it.get("precision") or "", "valid_from": it.get("valid_from") or "",
                  "session": sid, "messages": said}
        # a date stands only on the person's own words: date_from must be found in a line they said that it cites
        heard = " ".join(_fold(m.get("text") or "") for m in messages if m["id"] in said and m["id"] in said_by_user)
        dated = fields["happens_at"] or fields["ends_at"] or fields["valid_from"]
        if kind == "event" and not dated and _told(it.get("date_from") or "", heard):
            # a day of the month said with no month ("the 26th"): code counts it from the line that said it
            line = next((m.get("ts") or "" for m in messages if m["id"] in said and m["id"] in said_by_user), "")
            fields["happens_at"] = dated = _day_of_month(it.get("date_from") or "", line)
            fields["precision"] = "day" if dated else ""
        if dated and not _told(it.get("date_from") or "", heard):
            fields.update(happens_at="", ends_at="", valid_from="", precision="")
            out["undated"] = True
        elif dated and not fields["precision"]:
            fields["precision"] = _grain(it.get("date_from") or "", fields["happens_at"] or fields["valid_from"])
        out["said"] = said
        try:
            if rel == "add":
                same = memory._same_as(text)
                if same:
                    memory.came_up([same])
                    out.update(result="already known: came up", id=same)
                    continue
                fields.pop("kind")
                mid = memory.remember(text, kind=kind, source="reflect", **fields)
                result["added"].append(mid)
            else:
                mid = memory.relate(target, rel, text, source="reflect", **fields)
                if rel in ("change", "correct"):
                    result.setdefault("changed", []).append({"old": target, "new": mid, "relation": rel})
            out.update(applied=True, id=mid, result="saved")
        except ValueError as e:
            out["result"] = str(e)


UPDATE_PROMPT = """\
You check one thing for Nova's memory. Each NEW item below was just learned, with the person's own words it came \
from. Under it: older items it may replace (older), the item it replaces (REPLACES), and other current items about the \
same people, places or things (linked).
1. answers: for each older item the new one replaces, change (the world changed or they changed their mind, so the \
older one is no longer true), correct (the older one was wrong), or refine (the same thing, the new one only adds \
detail). An older item can be replaced only by news about the same thing; two things that can both be true stay. When \
the new item replaces none, give one answer with older_id 0 and none.
2. items: for each NEW item that replaces something (REPLACES, or an older item you answered change or correct): \
text_now, the new item written so it stands alone as if the older one never existed: what holds now, with no word \
of what it used to be, of a change or of a correction (empty when it already reads so); also_ended, the linked items \
that can no longer be true now (the manager at a job that ended); still_true, the linked items that still hold."""

UPDATE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "answers": {"type": "array", "items": {
            "type": "object",
            "properties": {"new_id": {"type": "integer"}, "older_id": {"type": "integer"},
                           "relation": {"type": "string", "enum": ["change", "correct", "refine", "none"]}},
            "required": ["new_id", "older_id", "relation"], "additionalProperties": False}},
        "items": {"type": "array", "items": {
            "type": "object",
            "properties": {"new_id": {"type": "integer"}, "text_now": {"type": "string"},
                           "also_ended": {"type": "array", "items": {"type": "integer"}},
                           "still_true": {"type": "array", "items": {"type": "integer"}}},
            "required": ["new_id", "text_now", "also_ended", "still_true"], "additionalProperties": False}},
    },
    "required": ["answers", "items"],
    "additionalProperties": False,
}
ALSO_ENDED_MAX = 3


def update_check(memory: Memory, added: list[int], client, model: str, changed: list[dict] | None = None,
                 lines: dict[int, list[str]] | None = None) -> dict:
    """The narrow second look (docs/design/memory.md 4.2a), one small call for the conversation: for new items that
    have candidates to replace (Memory.update_candidates), whether they replace them; for every item that replaces
    another (a change or correction, given or found here), its text as it holds now, and which items about the same
    people, places or things ended with it (at most three, each logged). No candidate and no change, no call."""
    batch, cands, linked, replaces = [], {}, {}, {}
    fresh = set(added) | {c["new"] for c in changed or []}
    for c in changed or []:
        replaces.setdefault(c["new"], set()).add(c["old"])
    for mid in list(dict.fromkeys([*added, *replaces])):
        it = memory.item(mid)
        if not it or it["status"] != "live" or it["valid_until"]:
            continue
        got = [] if mid in replaces else memory.update_candidates(mid, skip=fresh)
        if not got and mid not in replaces:
            continue
        cands[mid] = {c["id"] for c in got}
        olds = [memory.item(o) for o in replaces.get(mid, ())]
        olds = [o for o in olds if o]
        near = {o["id"] for o in olds} | cands[mid] | {mid}
        link = []
        for o in [*olds, *got]:
            link += [x for x in memory.linked(o["id"], skip=near | {x["id"] for x in link}, n=4)]
        linked[mid] = {x["id"] for x in link[:6]}
        said = "".join(f"\n  said: {_clip(t, 300)}" for t in (lines or {}).get(mid, [])[:3])
        fixed = ["  REPLACES what this same item said before, which was wrong"] if mid in replaces.get(mid, ()) else []
        batch.append(f"NEW {_record(it)}{said}\n" + "\n".join(
            fixed + [f"  REPLACES {_record(o)}" for o in olds if o["id"] != mid] + [f"  older {_record(c)}" for c in got]
            + [f"  linked {_record(x)}" for x in link[:6]]))
    out: dict[str, Any] = {"asked": len(batch), "applied": [], "restated": [], "also_ended": [], "still_true": []}
    if not batch:
        return out
    try:
        resp = client.messages.create(
            model=model, max_tokens=1500, system=UPDATE_PROMPT,
            messages=[{"role": "user", "content": "\n\n".join(batch)}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": UPDATE_SCHEMA}})
        out["usage"] = wire.usage_line(getattr(resp, "usage", None))
        text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), "")
        data = wire.loads_json(text) or {}
    except Exception as e:
        out["error"] = type(e).__name__
        return out
    for a in data.get("answers") or []:
        new, old, rel = int(a.get("new_id") or 0), int(a.get("older_id") or 0), a.get("relation")
        if rel in ("change", "correct", "refine") and old in cands.get(new, ()) and memory.supersede(old, new, rel):
            out["applied"].append({"new": new, "older": old, "relation": rel})
            if rel in ("change", "correct"):
                replaces.setdefault(new, set()).add(old)
    for x in data.get("items") or []:
        new = int(x.get("new_id") or 0)
        if new not in replaces or new not in linked:
            continue
        now = strip_date_mark(str(x.get("text_now") or ""))
        cur = memory.item(new)
        if now and cur and now != cur["text"] and not scan_text(now):
            try:
                memory.relate(new, "refine", now, source="update")
                out["restated"].append(new)
            except ValueError:
                pass
        for old in [int(i) for i in x.get("also_ended") or [] if int(i) in linked[new]][:ALSO_ENDED_MAX]:
            if memory.supersede(old, new, "change", source="update"):
                out["also_ended"].append({"new": new, "ended": old})
        out["still_true"] += [int(i) for i in x.get("still_true") or [] if int(i) in linked[new]]
    return out


def _told(date_from: str, heard: str) -> bool:
    """Whether the words given for a date are the person's: found as said, or each number and each longer word in them
    said (the model may drop or add a small word, never a number or a word that carries meaning)."""
    words, heard = _fold(date_from), _fold(heard)
    if not words:
        return False
    if f" {words} " in f" {heard} ":
        return True
    said = set(heard.split())
    nums = [w for w in words.split() if any(c.isdigit() for c in w)]
    rest = [w for w in words.split() if w not in nums]
    digits = {re.sub(r"\D", "", w) for w in said if any(c.isdigit() for c in w)}
    long = [w for w in rest if len(w) >= 4]
    return bool(nums or long) and all(re.sub(r"\D", "", w) in digits for w in nums) and all(w in said for w in long)


def _day_of_month(date_from: str, ts: str) -> str:
    """The next day with the one day-of-month number the words give, on or after the line's day, when they name no
    month (the calendar's own month names, formatted by code); "" otherwise."""
    try:
        day = datetime.fromisoformat(ts).date()
    except (TypeError, ValueError):
        return ""
    words = _fold(date_from).split()
    names = {datetime(2000, m, 1).strftime(f).lower() for m in range(1, 13) for f in ("%B", "%b")}
    nums = [int(re.sub(r"\D", "", w)) for w in words if any(c.isdigit() for c in w)]
    if names & set(words) or len(nums) != 1 or not 1 <= nums[0] <= 31:
        return ""
    y, m = day.year, day.month
    for _ in range(3):
        if nums[0] <= calendar.monthrange(y, m)[1] and date(y, m, nums[0]) >= day:
            return date(y, m, nums[0]).isoformat()
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return ""


def _grain(date_from: str, when: str) -> str:
    """The grain of a date the person gave: month when their words name its month and give no number besides the
    year, otherwise day. The month's name is the calendar's own for that date."""
    try:
        d = datetime.fromisoformat(when[:10])
    except (TypeError, ValueError):
        return "day"
    words = _fold(date_from).split()
    nums = [w for w in words if any(c.isdigit() for c in w) and re.sub(r"\D", "", w) != str(d.year)]
    return "month" if d.strftime("%B").lower() in words and not nums else "day"


def _fold(text: str) -> str:
    """Lower case, letters and digits only, single spaces: for finding a person's words in a line."""
    return " ".join(re.sub(r"[^\w]+", " ", str(text).lower()).split())


def _failed(store, sid: int, messages: list[dict], result: dict, key: str, why: str) -> dict:
    attempts = int(store.get_state(key, 0) or 0) + 1
    store.set_state(key, attempts)
    if attempts >= MAX_ATTEMPTS:  # give up: keep a simple title so history still reads well
        store.end_session(sid, title=_fallback_title(messages))
        store.mark_reflected(sid)
    log.warning("reflect session %s failed (attempt %s): %s", sid, attempts, why)
    result["error"] = why
    result["attempts"] = attempts
    return result


def reflect_pending(store, memory: Memory, skills: Skills, client_factory: Callable[[], Any],
                    settings=None, limit: int = 5) -> list[dict]:
    """Catch up on ended conversations that were never reviewed (for Nova's startup)."""
    return [reflect(store, memory, skills, client_factory, s["id"], settings=settings)
            for s in store.pending_reflection(limit)]
