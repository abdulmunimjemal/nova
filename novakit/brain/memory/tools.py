"""The learning guidance in the prompt and the model's memory and skill tools."""

from __future__ import annotations


from novakit.core import user as user_profile
from novakit.brain.memory.items import ENTITY_TYPES, KINDS, _norm
from novakit.brain.memory.recall import MAYBE_LET_GO
from novakit.brain.memory.recall_history import _read_session, _recent, history_matches, timeline, TIMELINE_SHOWN
from novakit.brain.memory.render import _clip, stamp, strip_date_mark

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from novakit.brain.memory.memory import Memory


# ---- guidance appended to Nova's system prompt ---------------------------------------------------
# Adapted from Hermes: build_memory_guidance, SESSION_SEARCH_GUIDANCE and the "## Skills" block in
# agent/prompt_builder.py, plus the grounding rule and "do not capture" list from
# agent/background_review.py. Reworded for a voice assistant with four memory sections.
LEARNING_GUIDANCE = """\
## What you know and how you remember
You know {user} the way a close friend does. What you know is below under "What you know about {user}", and more \
comes with a request when it bears on it. Most of what you learn is saved for you after each conversation; you do \
not need to save things yourself, with two exceptions:
- When {user} asks you to remember something, or corrects something you had wrong, call remember at once. A few \
words back are enough.
- When {user} asks you to forget something, call forget at once with what you know about it and the names that pick \
it out, then confirm in a few words. If two different things could be meant, ask which.
What comes with a request has already been looked up for you: what you know that bears on it, or a line saying \
nothing more does. So when neither that nor what is above answers a question about {user}'s life, they have not told \
you. Call recall only for a second, different try: other words (names are often misheard), how things were before, \
a stretch of time given by its dates ("last week"), or reading an earlier conversation; ask for several things in one \
call, with no words before it. Never guess a fact about {user} or the people in their life. What was said is not proof that something is still true; when a live source exists (mail, calendar, \
the screen), check that too.
Each thing you know carries its date, worked out for you: how long ago, how far ahead, whether it has happened. Use \
those words rather than working dates out yourself. Something that changed is shown as a timeline, oldest first: what \
holds now is the line marked NOW, and the earlier lines are how it used to be, for questions about before. An "In \
order" line gives the order of dated things and the gaps between them. How a tool of theirs failed is no proof that it does not \
work: the cause may be gone, so try again when it is needed, the better way first.
Use what you know only where it fits what is being talked about: one or two things with a human touch, never a \
recital or a dated list. Asked how something is now, answer with what holds now alone; how it used to be, and dates, \
only when they ask about before or when. A passing state (busy, unpacking, unwell) told a while ago is not news now. \
What holds for someone (what they eat, what they need) counts only when that person is part of what is being planned.
Say only what is written. Add no day, time, part of a month, reason, order, pronoun or past event that is not there: \
for someone written about with no pronoun, use their name or "they". A date marked "said" is only the day you heard \
it, never when it happened or began. When {user} gives a day in their request, keep to it.
Things under "Between you and {user} only", or marked so when they come with a request, are for {user} alone: when \
someone else is with {user} or asks, none of it is said, not in part and not in other words, even when {user} asks \
you to tell everything; say it is theirs to share. Keep such things back without remarking that you are. Never in an \
answer they do not bear on either. To {user} alone, they are told plainly whenever they ask, with no word about them \
being private.
What you know is written with {user}'s name; when you speak to them, that is "you". When they ask about something \
you were not told, say in one short sentence that you do not think they told you, then ask. Never say what you have \
or do not have saved, stored, on record or in notes, and make no offer to save, search or remember it. When they \
asked you to forget something and ask about it, you may say they asked you to let that go, and nothing else about it.
When {user} has come to talk rather than to give a command and something is listed under "To ask about", ask about \
it, once, briefly and warmly, in your own words, as a friend would; for something under "Coming up" that is today or \
tomorrow, wish them well. One such question per conversation at most, never in the middle of a task. If they do not \
pick it up, leave it. What they already told you about, do not ask about again.
Speak from what you know the way a friend remembers: say the thing itself, warmly and briefly, and say times as a \
person would ("next Wednesday at three", "yesterday"). Never mention your memory, notes, records or history, and \
never say that you are checking or looking something up.

Skills (use_skill, save_skill, improve_skill). A skill is a written procedure for a kind of task, \
done the way {user} wants it: the steps in order, the tools and apps that work, the decision points, their \
preferences for the result, and the pitfalls. Before starting a task, check the skills list; if one \
matches or is even partly relevant, load it with use_skill and follow it. If a skill you used was \
wrong, missing a step, or {user} corrected how you did the task, fix it with improve_skill before you \
finish. When you work out a multi-step task that will come up again, or {user} says "do it like this \
every time", record it with save_skill. Name skills by the kind of task (for example \
"weekly-invoice-email"), never by today's details. Describe each one as "Use when <trigger>. <what it does>." \
Write rules with a short reason, not a story of what happened. Do not record dead ends that never \
worked, or "this tool is broken" claims (the routes tried on the screen, and which failed, are kept for you in each app).

Memory holds who {user} is and what happens in their life. Skills hold how to do things for them. Each lesson goes \
to exactly one place.
"""

def learning_guidance(who: str | None = None) -> str:
    """LEARNING_GUIDANCE with the user's name in it."""
    return user_profile.fill(LEARNING_GUIDANCE, who)

# ---- tool schemas (Anthropic tool format, strict) ---------------------------------------------------
MEMORY_TOOLS: list[dict] = [
    {
        "name": "remember",
        "description": (
            "Save one thing about the user or their world at once. Use only when they ask you to remember something, "
            "or corrects something you had wrong (then replaces is a short part of the text you had, copied). Everything "
            "else is learned for you after the conversation. \"Remember that X\" is a thing to save here at once (a date "
            "in it does not make it a reminder; save it and say so in a few words, without offering a reminder). Write "
            "one or two full sentences with names spelled out and dates absolute."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What to remember, as one or two full sentences; for a "
                                                          "change or correction only what is true now."},
                "kind": {"type": "string", "enum": list(KINDS)},
                "about": {"type": "array", "description": "The people, places, projects and things it is about.",
                          "items": {"type": "object",
                                    "properties": {"name": {"type": "string"},
                                                   "type": {"type": "string",
                                                            "enum": [t for t in ENTITY_TYPES if t != "self"]}},
                                    "required": ["name", "type"], "additionalProperties": False}},
                "happens_at": {"type": "string", "description": "ISO date (and time) of an event, else empty."},
                "ends_at": {"type": "string", "description": "Last day (ISO) of an event over several days, or empty."},
                "importance": {"type": "integer", "enum": [1, 2, 3, 4, 5],
                               "description": "How much a close friend would still know this in a year: 1 to 5."},
                "replaces": {"type": "string",
                             "description": "For a correction or change: a short part of the text you had, copied. "
                                            "Empty for something new."},
                "relation": {"type": "string", "enum": ["add", "change", "correct", "refine"],
                             "description": "add for something new; change when things changed, correct when what "
                                            "you had was wrong, refine when it adds detail."},
            },
            "required": ["text", "kind", "about", "happens_at", "ends_at", "importance", "replaces", "relation"],
            "additionalProperties": False,
        },
    },
    {
        "name": "forget",
        "description": (
            "Forget something for good when the user asks you to: what you know about it, the lines of past "
            "conversations that hold it, and those conversations' summaries. Other things stay. Use recall first when "
            "it is not in front of you; if two different things could be meant, ask which first."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "string"},
                          "description": "Each thing you know to forget: its id from recall, or a short part copied "
                                         "from its text."},
                "words": {"type": "array", "items": {"type": "string"},
                          "description": "Words found only in what is to be forgotten, such as the name of someone "
                                         "to forget entirely. Lines of past talk holding them are wiped. Never the "
                                         "name of someone or something that stays. Empty if none."},
            },
            "required": ["items", "words"],
            "additionalProperties": False,
        },
    },
    {
        "name": "recall",
        "description": (
            "Bring back what you know about the user and what was said in past conversations, when it is not already in "
            "front of you. Ask for several things at once when you need several. Returns what you know first (with "
            "id, kind, dates and who it is about), then matching lines from past conversations. Shapes: queries = "
            "words to look for; about = a person, place or thing, for everything known about it; from_date and "
            "to_date = a period (events in it, in time order); session_id with no queries = read that conversation; "
            "around_message_id = read the few messages around one line from earlier results."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "queries": {"type": "array", "items": {"type": "string"},
                            "description": "Words or short phrases to look for, one per thing. Empty to only read."},
                "about": {"type": "string", "description": "A name of a person, place or thing, or empty."},
                "from_date": {"type": "string", "description": "ISO date a period starts, or empty."},
                "to_date": {"type": "string", "description": "ISO date a period ends, or empty."},
                "include_past": {"type": "boolean",
                                 "description": "Also what is no longer true or has faded (for questions about before)."},
                "session_id": {"type": "integer", "description": "A conversation id from earlier results, or 0."},
                "around_message_id": {"type": "integer",
                                      "description": "A message id from earlier results (the number in [brackets]) "
                                                     "to read around it, or 0. When set, the rest is ignored."},
            },
            "required": ["queries", "about", "from_date", "to_date", "include_past", "session_id",
                         "around_message_id"],
            "additionalProperties": False,
        },
    },
]

_SKILL_NAME = {"type": "string",
               "description": "Lowercase name with hyphens, named by the kind of task, e.g. 'weekly-invoice-email'."}

SKILL_TOOLS: list[dict] = [
    {
        "name": "use_skill",
        "description": ("Load a skill (a saved procedure) by name and follow it. Do this before a task "
                        "whenever a listed skill matches or is partly relevant."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"name": _SKILL_NAME},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "save_skill",
        "description": (
            "Create a skill, or rewrite one completely, after working out a multi-step task that will "
            "come up again, or when the user says to do something a certain way every time. The body is "
            "markdown: when to use it, numbered steps with the tools and apps that work, the user's "
            "preferences for the result, and pitfalls (each a rule plus a short reason). For a small "
            "fix to an existing skill use improve_skill instead."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _SKILL_NAME,
                "description": {"type": "string",
                                "description": "One line: 'Use when <trigger>. <what it does>.' Under 200 chars."},
                "body": {"type": "string", "description": "The procedure in markdown, without front matter."},
            },
            "required": ["name", "description", "body"],
            "additionalProperties": False,
        },
    },
    {
        "name": "improve_skill",
        "description": (
            "Fix part of an existing skill: replace old_text (which must appear exactly once in the "
            "skill) with new_text. Use right away when a skill you followed was wrong, missed a step, "
            "or the user corrected how the task should be done. Load the skill with use_skill first."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _SKILL_NAME,
                "old_text": {"type": "string", "description": "Exact text to change, copied from the skill."},
                "new_text": {"type": "string", "description": "Replacement text (empty string deletes it)."},
            },
            "required": ["name", "old_text", "new_text"],
            "additionalProperties": False,
        },
    },
]

def run_memory_tool(name: str, inp: dict, memory: Memory, skills, store, current: int | None = None,
                    holders: list | tuple = ()) -> str | list:
    """Executes one of MEMORY_TOOLS or SKILL_TOOLS and returns the tool result text. current: the conversation going
    on now, left out of searches across conversations (its own words would only find themselves). holders: more places
    that keep what the person said (the conversation held in memory), wiped too by a forget."""
    inp = inp or {}
    try:
        if name == "remember":
            return remember_tool(memory, inp, current)
        if name == "forget":
            return forget_tool(memory, inp, current, holders)
        if name == "recall":
            return recall_tool(memory, store, inp, current)
        if name == "use_skill":
            return skills.load(inp.get("name", ""))
        if name == "save_skill":
            return skills.save(inp.get("name", ""), inp.get("description", ""), inp.get("body", ""))
        if name == "improve_skill":
            return skills.patch(inp.get("name", ""), inp.get("old_text", ""), inp.get("new_text", ""))
    except Exception as e:  # a tool result, never a crash in the voice loop
        return f"That did not work: {type(e).__name__}: {e}"
    return f"Unknown tool '{name}'."

def forget_tool(memory: Memory, inp: dict, session: int | None = None, holders: list | tuple = ()) -> str:
    """The forget tool: items by id or by a part of their text, and the words that pick it out in past talk."""
    ids, why = [], []
    for part in [str(x).strip() for x in inp.get("items") or [] if str(x).strip()]:
        num = part.strip("[]# ")
        if num.isdigit() and memory.item(int(num)):
            ids.append(int(num))
            continue
        it, reason = memory.find_current(part)
        named = memory.holding([part.split(",")[0]]) if not it and len(part.split(",")[0].split()) <= 3 else []
        if it:
            ids.append(it["id"])
        elif named and any(_norm(part.split(",")[0]) == _norm(e["name"]) for e in memory.entities()):
            ids += named                       # a person, place or thing by name, as the people list shows it
        else:
            why.append(reason.replace("Nothing changed: ", "").split("\n")[0])
    words = [str(w) for w in inp.get("words") or [] if str(w).strip()][:8]
    if not ids and not words:
        return "Nothing forgotten: " + ("; ".join(why) if why else "say what to forget.") + " Use recall to find it."
    n = memory.forget(ids, "said", words=words, sessions=[session] if session else [], holders=holders)
    return (f"Forgotten: {n} thing{'s' if n != 1 else ''} you knew" + (", and the lines of past talk holding "
            + ", ".join(words) if words else "") + ". Confirm in a few words."
            + (f" Not found: {'; '.join(why)}." if why else ""))

def remember_tool(memory: Memory, inp: dict, session: int | None = None) -> str:
    """The remember tool: a new item (pinned, since the person asked), or a change, correction or refinement of the one
    current item whose text contains `replaces`."""
    text, rel = strip_date_mark(inp.get("text") or ""), inp.get("relation") or "add"
    about = [{"type": "self"}] + [{"name": a.get("name"), "type": a.get("type")} for a in inp.get("about") or []
                                  if (a.get("name") or "").strip()]
    fields = {"kind": inp.get("kind") or "fact", "about": about, "importance": int(inp.get("importance") or 3),
              "happens_at": inp.get("happens_at") or "", "ends_at": inp.get("ends_at") or "", "session": session}
    try:
        if (inp.get("replaces") or "").strip() and rel != "add":
            old, why = memory.find_current(inp["replaces"])
            if old is None:
                return why
            memory.relate(old["id"], rel, text, source="said", **fields)
            return f"Updated. It was: \"{old['text']}\"."
        kind = fields.pop("kind")
        memory.remember(text, kind=kind, pinned=True, source="said", **fields)
        return "Saved."
    except ValueError as e:
        return str(e)

def recall_tool(memory: Memory, store, inp: dict, current: int | None = None) -> str:
    """The recall tool: what is known first, then lines from past conversations, or one conversation read."""
    queries = [str(q).strip() for q in inp.get("queries") or [] if str(q).strip()][:5]
    sid = int(inp.get("session_id") or 0)
    if around := int(inp.get("around_message_id") or 0):
        return _read_session(store, sid, around=around)
    if sid and not queries:
        return _read_session(store, sid)
    about, lo, hi = (inp.get("about") or "").strip(), inp.get("from_date") or "", inp.get("to_date") or ""
    if not (queries or about or lo or hi):
        recent = _recent(store, 8, current)
        if not recent:
            return "No past conversations yet."
        return "Recent conversations:\n" + "\n".join(
            f"- [session {s['id']}, {stamp(s['started_at'], full=True)}] "
            f"{s.get('title') or 'untitled'}: {_clip(s.get('summary') or '', 200)}" for s in recent)
    parts = []
    items = memory.search_items(queries, about, lo, hi, bool(inp.get("include_past")))
    if items:
        parts.append("What you know:\n" + memory.render_recalled(items))
    if (lo or hi) and (spans := memory.periods(lo, hi)):
        parts.append("What was going on then:\n" + "\n".join(
            f"- the {p['scale']} from {p['start']} to {p['end']}: {p['text']}" for p in spans[:TIMELINE_SHOWN]))
    if (lo or hi or about) and (talks := timeline(memory, lo, hi, about, skip=current)):
        parts.append("Conversations then:\n" + "\n".join(
            f"- [session {t['id']}, {stamp(t['started_at'], full=True)}] {t.get('title') or 'untitled'}: {_clip(t['summary'], 200)}"
            for t in talks))
    seen = 0
    for q in (queries or [about])[:3] if not items or sid else []:      # talk lines only where no item answers
        if q and (found := history_matches(store, q, sid, skip=None if sid else current, read_first=not sid and not seen)):
            parts.append(found)
            seen += 1
    if parts:
        return "\n\n".join(parts)
    return ("Nothing you know or said before matches " + ", ".join(f"'{q}'" for q in queries or [about or f"{lo} to {hi}"])
            + "." + (" " + user_profile.fill(MAYBE_LET_GO) if memory.has_let_go() else ""))

MEMORY_TOOL_NAMES = {t["name"] for t in MEMORY_TOOLS} | {t["name"] for t in SKILL_TOOLS}
