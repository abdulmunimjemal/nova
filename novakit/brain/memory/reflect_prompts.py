"""What the model is told when it reviews a conversation, and the shapes it answers in (learning, the update check, and forgetting the rest)."""
from __future__ import annotations

from novakit.brain.memory.memory import KINDS, ENTITY_TYPES, PRECISIONS, ROLES


ABOUT_SCHEMA: dict = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "type": {"type": "string", "enum": [t for t in ENTITY_TYPES if t != "self"]},
            "relation_to_user": {"type": "string", "description": "Short, e.g. sister, manager, gym. Empty if none."},
            "other_names": {"type": "array", "items": {"type": "string"},
                            "description": "Other names they go by, as said (a nickname, a new name). Empty if none."},
            "role": {"type": "string", "enum": list(ROLES)},
        },
        "required": ["name", "type", "relation_to_user", "other_names", "role"],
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
valid_from for when something became true, with precision (day, or month when only the month was said, or yearly \
for a day that comes back every year, such as a birthday or an anniversary: code shows its next time). A date with \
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
manager, a coworker, a teammate) is also about that place or group, so it ends with it; someone who goes by another \
name (a nickname, a new name) is one person, with that name under other_names. """ + CUE_RULE + """ importance from 1 to 5: how much a close friend would be \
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


FORGET_REST_PROMPT = """\
{User} asked Nova to forget something. The saved items below still mention it, though they were not part of the \
request. For each: rewrite, with its text saying everything else it says and nothing of what was forgotten (no name, \
place or detail of it, not even as where they came from or what came before); forget, when it is only about what was \
forgotten; keep, when it shares a word but does not speak of what was forgotten."""


FORGET_REST_SCHEMA: dict = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "action": {"type": "string", "enum": ["rewrite", "forget", "keep"]},
                       "text": {"type": "string"}},
        "required": ["id", "action", "text"], "additionalProperties": False}}},
    "required": ["items"],
    "additionalProperties": False,
}
