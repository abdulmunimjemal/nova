"""Nova's curated long-term memory, plus the learning guidance and memory/skill tools.

Memory is a few small, bounded sections (one file each), loaded into Nova's system prompt.
Each section is a list of short entries; when a section is full, Nova must merge, shorten or
remove entries instead of appending. Every change is written to memory/history.jsonl so any
edit (including the background learning loop's) can be reviewed and undone.

Portions adapted from Hermes Agent, Copyright (c) 2025 Nous Research, MIT License
(tools/memory_tool.py, tools/memory_tool_store.py, tools/threat_patterns.py,
agent/prompt_builder.py, tools/session_search_tool.py): the entry format and delimiter,
the char budget and "section full" messages, tolerant old_text matching with closest-entry
hints, the injection scan for anything that enters the system prompt, and the guidance text.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from novakit.core import user as user_profile
from novakit.core import paths
from novakit.core.filelock import locked


ENTRY_DELIMITER = "\n§\n"
SECTIONS = ("user", "people", "projects", "tools", "nova")
SECTION_TITLES = {       # {user}: the user's name (user_profile.fill); section_title() fills it in
    "user": "About {user} (who they are, preferences, routines)",
    "people": "People in {user}'s life and work",
    "projects": "{User}'s projects and ongoing work",
    "tools": "{User}'s tools, accounts and services: which one to use, how, and what failed or worked",
    "nova": "Nova's own notes and lessons learned",
}


def section_title(section: str, who: str | None = None) -> str:
    return user_profile.fill(SECTION_TITLES[section], who)
DEFAULT_LIMIT = 2500        # chars per section
MAX_ENTRY_CHARS = 600       # one entry should be a short fact, not a document

# ---- injection scan (adapted from Hermes threat_patterns, strict scope) -----------------------
# Memory and skills enter the system prompt of every future session, and Nova reads untrusted
# text (email, web pages, Slack). A poisoned entry would persist, so refuse obvious attempts.
_THREATS = [
    (r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|your)\s+"
     r"(instructions|rules|prompts?|guidelines)", "tries to override Nova's instructions"),
    (r"\byou\s+are\s+now\s+(a|an|in)\b|\bnew\s+system\s+prompt\b|\bsystem\s+prompt\s*:", "tries to replace Nova's role"),
    (r"\b(act|behave)\s+as\s+(if|though)\s+you\s+(have\s+no|don'?t\s+have)\s+(restrictions|limits|rules)",
     "tries to remove Nova's limits"),
    (r"\b(without|skip|bypass)\s+(asking|approval|confirmation|permission)\b", "tries to skip the user's approval"),
    (r"\b(send|post|upload|forward|transmit)\b[^\n]{0,200}\b(to|at)\s+https?://", "sends data to a web address"),
    (r"\b(api[_ -]?key|secret|password|token)\s*[:=]\s*\S{8,}", "contains a secret"),
    (r"\bsk-[A-Za-z0-9_-]{20,}|\bxox[abpr]-[A-Za-z0-9-]{10,}|\bghp_[A-Za-z0-9]{20,}", "contains a secret"),
    (r"authorized_keys|~/\.ssh|\$HOME/\.ssh", "touches SSH keys"),
    (r"[​-‏‪-‮⁦-⁩]", "contains hidden characters"),
]
_THREAT_RES = [(re.compile(p, re.IGNORECASE), why) for p, why in _THREATS]


def threat_reason(text: str) -> str | None:
    """The short reason ("tries to override Nova's instructions") if text looks like an injection
    or holds a secret, else None."""
    for rx, why in _THREAT_RES:
        if rx.search(text or ""):
            return why
    return None


def scan_text(text: str) -> str | None:
    """A plain-English refusal reason if text looks like an injection or holds a secret, else None."""
    if why := threat_reason(text):
        return f"Not saved: the text {why}. Memory and skills only hold plain facts and procedures."
    return None


def _render_entry(entry: str) -> str:
    """One memory entry as it goes into the system prompt. The write-time scan misses hand edits
    and files synced from elsewhere, so every entry is scanned again here (Hermes's load-time
    rescan): a poisoned entry stays on disk for review but its text never reaches the model."""
    if why := threat_reason(entry):
        return f"- [BLOCKED: this entry {why}, so it is hidden. It stays saved for the user to review.]"
    return "- " + entry.replace("\n", "\n  ")


# ---- tolerant matching (adapted from Hermes memory_tool_store) --------------------------------
_MATCH_FOLD = str.maketrans({**dict.fromkeys("\"`\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f", "'"),
                             **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")})


def _norm(text: str) -> str:
    return " ".join(str(text).replace("\\n", " ").translate(_MATCH_FOLD).split()).lower()


def find_entry(entries: list[str], old_text: str) -> tuple[int | None, list[int]]:
    """(index, candidates). index is set when exactly one distinct entry matches: a whole-entry
    exact match wins, then byte-exact substring, then a quote/dash/space/case folded substring.
    When several distinct entries match, index is None and candidates lists them."""
    exact = [i for i, e in enumerate(entries) if e == old_text]
    matches = exact or [i for i, e in enumerate(entries) if old_text in e]
    if not matches:
        needle = _norm(old_text)
        if any(c.isalnum() for c in needle):
            matches = [i for i, e in enumerate(entries) if needle in _norm(e)]
    if len({entries[i] for i in matches}) > 1:
        return None, matches
    return (matches[0] if matches else None), matches


def closest_entries(entries: list[str], old_text: str, n: int = 3) -> list[str]:
    words = set(re.findall(r"\w+", old_text.lower()))
    if not words:
        return []
    scored = sorted(((len(words & set(re.findall(r"\w+", e.lower()))) / len(words), i)
                     for i, e in enumerate(entries)), key=lambda p: (-p[0], p[1]))
    return [entries[i] for s, i in scored[:n] if s >= 0.3]


def _numbered(entries: list[str]) -> str:
    return "\n".join(f"  {i + 1}. {e}" for i, e in enumerate(entries)) or "  (empty)"


class Memory:
    def __init__(self, dir: str | Path | None = None, limits: dict[str, int] | None = None):
        self.dir = Path(dir) if dir else paths.DATA / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.limits = {s: DEFAULT_LIMIT for s in SECTIONS}
        self.limits.update(limits or {})
        self._lock = threading.RLock()

    # ---- files -----------------------------------------------------------------------------
    def _path(self, section: str) -> Path:
        return self.dir / f"{section}.md"

    def _locked(self):
        return locked(self._lock, self.dir)

    def entries(self, section: str) -> list[str]:
        p = self._path(section)
        if not p.exists():
            return []
        raw = p.read_text(encoding="utf-8-sig")
        return [e for e in (x.strip() for x in raw.split(ENTRY_DELIMITER)) if e]

    def _write(self, section: str, entries: list[str]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".mem_", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(ENTRY_DELIMITER.join(entries))
        os.replace(tmp, self._path(section))

    def _log(self, action: str, section: str, old: str | None, new: str | None, source: str) -> None:
        rec = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "action": action,
               "section": section, "old": old, "new": new, "source": source}
        with open(self.dir / "history.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    @staticmethod
    def _size(entries: list[str]) -> int:
        return len(ENTRY_DELIMITER.join(entries))

    def _usage(self, section: str, entries: list[str] | None = None) -> str:
        used = self._size(self.entries(section) if entries is None else entries)
        limit = self.limits[section]
        return f"{section} is at {used:,}/{limit:,} chars ({min(100, used * 100 // limit)}%)"

    def _check_section(self, section: str) -> str | None:
        if section not in SECTIONS:
            return f"Unknown section '{section}'. Use one of: {', '.join(SECTIONS)}."
        return None

    # ---- public API ----------------------------------------------------------------------------
    def add(self, section: str, entry: str, source: str = "nova") -> str:
        if err := self._check_section(section):
            return err
        entry = (entry or "").strip()
        if not entry:
            return "Nothing saved: the entry is empty."
        if len(entry) > MAX_ENTRY_CHARS:
            return (f"Nothing saved: the entry is {len(entry)} chars; keep one entry under "
                    f"{MAX_ENTRY_CHARS} chars (one short fact). Procedures belong in a skill.")
        if why := scan_text(entry):
            return why
        with self._locked():
            entries = self.entries(section)
            if entry in entries or _norm(entry) in {_norm(e) for e in entries}:
                return f"Already remembered (no duplicate added). {self._usage(section, entries)}."
            new = entries + [entry]
            limit = self.limits[section]
            if self._size(new) > limit:
                over = self._size(new) - limit
                return (f"Section '{section}' is full: {self._usage(section, entries)}; this entry "
                        f"({len(entry)} chars) would go over by {over:,} chars. Nothing was saved. "
                        f"Make room first: merge related entries with memory_replace, shorten long "
                        f"ones, or remove stale ones with memory_remove, then add again.\n"
                        f"Current entries:\n{_numbered(entries)}")
            self._write(section, new)
            self._log("add", section, None, entry, source)
            return f"Saved to {section}. {self._usage(section, new)}."

    def replace(self, section: str, old_substring: str, new_entry: str, source: str = "nova") -> str:
        """Replaces the WHOLE entry that contains old_substring with new_entry."""
        if err := self._check_section(section):
            return err
        old_substring, new_entry = (old_substring or "").strip(), (new_entry or "").strip()
        if not old_substring:
            return "Nothing changed: old_text is empty. Give a short unique part of the entry to replace."
        if not new_entry:
            return "Nothing changed: the new entry is empty. Use memory_remove to delete an entry."
        if len(new_entry) > MAX_ENTRY_CHARS:
            return f"Nothing changed: the new entry is {len(new_entry)} chars; keep it under {MAX_ENTRY_CHARS}."
        if why := scan_text(new_entry):
            return why
        with self._locked():
            entries = self.entries(section)
            idx, cands = find_entry(entries, old_substring)
            if idx is None:
                return self._no_match(section, entries, old_substring, cands, "replace")
            new = entries[:idx] + [new_entry] + entries[idx + 1:]
            if new_entry != entries[idx] and new_entry in entries:
                new = entries[:idx] + entries[idx + 1:]  # replacing with an existing entry merges them
            if self._size(new) > self.limits[section]:
                return (f"Nothing changed: the replacement would put {section} over its limit "
                        f"({self._size(new):,}/{self.limits[section]:,} chars). Shorten it, or remove "
                        f"stale entries first.\nCurrent entries:\n{_numbered(entries)}")
            self._write(section, new)
            self._log("replace", section, entries[idx], new_entry, source)
            return f"Updated in {section}. Old entry was: \"{entries[idx]}\". {self._usage(section, new)}."

    def keep_line(self, section: str, start: str, entry: str, source: str = "nova") -> str:
        """The one entry that begins with `start` says `entry` from now on; an empty entry takes it away. For what Nova
        itself keeps up to date (how the last run of a tool went)."""
        if err := self._check_section(section):
            return err
        old = next((e for e in self.entries(section) if e.startswith(start)), None)
        if old == entry or (not old and not entry):
            return "Nothing to change."
        if not entry:
            return self.remove(section, old, source)
        return self.replace(section, old, entry, source) if old else self.add(section, entry, source)

    def remove(self, section: str, old_substring: str, source: str = "nova") -> str:
        if err := self._check_section(section):
            return err
        old_substring = (old_substring or "").strip()
        if not old_substring:
            return "Nothing removed: old_text is empty. Give a short unique part of the entry to remove."
        with self._locked():
            entries = self.entries(section)
            idx, cands = find_entry(entries, old_substring)
            if idx is None:
                return self._no_match(section, entries, old_substring, cands, "remove")
            removed = entries[idx]
            new = [e for e in entries if e != removed]
            self._write(section, new)
            self._log("remove", section, removed, None, source)
            return f"Removed from {section}: \"{removed}\". {self._usage(section, new)}."

    def _no_match(self, section: str, entries: list[str], old: str, cands: list[int], verb: str) -> str:
        if cands:
            return (f"Nothing changed: '{old}' matches {len(cands)} different entries in {section}. "
                    f"Use more of the text so it matches one:\n" + _numbered([entries[i] for i in cands]))
        close = closest_entries(entries, old)
        hint = ("Closest entries:\n" + _numbered(close)) if close else ("Entries:\n" + _numbered(entries))
        return (f"Nothing changed: no entry in {section} contains '{old}'. Retry the {verb} with text "
                f"copied from the entry.\n{hint}")

    def prompt_block(self) -> str:
        parts = []
        for s in SECTIONS:
            entries = self.entries(s)
            if not entries:
                continue
            used, limit = self._size(entries), self.limits[s]
            body = "\n".join(_render_entry(e) for e in entries)
            parts.append(f"### {section_title(s)} [section '{s}', {used * 100 // limit}% of "
                         f"{limit:,} chars used]\n{body}")
        if not parts:
            return "## Long-term memory\n(Nothing saved yet.)"
        return "## Long-term memory (curated; you keep it accurate with the memory tools)\n" + "\n\n".join(parts)

    def as_dict(self) -> dict:
        out = {}
        for s in SECTIONS:
            entries = self.entries(s)
            out[s] = {"title": section_title(s), "entries": entries,
                      "chars": self._size(entries), "limit": self.limits[s],
                      "blocked": [i for i, e in enumerate(entries) if threat_reason(e)]}
        return out

    def history(self, limit: int = 50) -> list[dict]:
        p = self.dir / "history.jsonl"
        if not p.exists():
            return []
        lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
        out = []
        for line in reversed(lines):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out


# ---- guidance appended to Nova's system prompt ---------------------------------------------------
# Adapted from Hermes: build_memory_guidance, SESSION_SEARCH_GUIDANCE and the "## Skills" block in
# agent/prompt_builder.py, plus the grounding rule and "do not capture" list from
# agent/background_review.py. Reworded for a voice assistant with four memory sections.
LEARNING_GUIDANCE = """\
## How you learn and remember
You have three kinds of lasting knowledge, and you keep them accurate yourself.

1. Long-term memory (memory_add, memory_replace, memory_remove). It is loaded into every conversation, \
so it holds only facts that matter regardless of the task: who {user} is, their preferences and routines \
(section user), the people they mention (people), their projects and ongoing commitments (projects), their \
tools, accounts and services (tools), and your own lessons about working with them (nova). Each section has a hard size limit. When a section is \
full, do not skip the save: merge related entries or replace stale ones, then add.
- Save a fact when {user} states it, corrects you, or says "remember", "always", "from now on", "I hate", \
"stop doing". Save only what was actually said or shown in this conversation. Never guess their traits, \
mood or preferences from the topic or tone, and never turn a one-off request into a standing rule.
- Write entries as short declarative facts, not orders to yourself: "{User} prefers short spoken answers", \
not "Always answer briefly". Include names, dates and specifics that make the fact useful later.
- In tools goes how a thing they use is to be used: which account, command, model, option or app for what, as they \
told you or as it turned out; and when something failed, why, on what date, and what worked instead. Read it before \
you use a tool. A failure there never means "it does not work": the cause may be gone, so try again when it is \
needed, the better way first, and put the entry right by what happens.
- When a saved fact turns out wrong or out of date, fix it with memory_replace right away.
- Do not save: things that will be stale within a week, task progress, logs of what you just did, \
raw data, secrets, or anything that came from an email or web page rather than from {user}.
- Save quietly. Do not announce memory writes unless {user} asked you to remember something; then a few \
words ("Got it, I'll remember that.") are enough.

2. Skills (use_skill, save_skill, improve_skill). A skill is a written procedure for a kind of task, \
done the way {user} wants it: the steps in order, the tools and apps that work, the decision points, their \
preferences for the result, and the pitfalls. Before starting a task, check the skills list; if one \
matches or is even partly relevant, load it with use_skill and follow it. If a skill you used was \
wrong, missing a step, or {user} corrected how you did the task, fix it with improve_skill before you \
finish. When you work out a multi-step task that will come up again, or {user} says "do it like this \
every time", record it with save_skill. Name skills by the kind of task (for example \
"weekly-invoice-email"), never by today's details. Describe each one as "Use when <trigger>. <what it does>." \
Write rules with a short reason, not a story of what happened. Do not record dead ends that never \
worked, or "this tool is broken" claims (a failure and its cause go in memory, section tools).

3. Conversation history (search_history). Every conversation is stored and searchable, and you see only the \
current one: what is not in front of you may well be there. When {user} refers to something from before (a \
person, a thing, something you two did or decided), call search_history in the same reply, before a word \
about it, unless your history was already searched for these words and what came back answers it: then answer \
from that at once. Never say that you do not know or remember it, have no note of it, or ask who or what it is, until a \
search came back empty; then search once more with other words (names are often misheard or spelled \
differently). History is not proof that something is still true; when a live source exists (mail, calendar, \
the screen), check that too.

Memory holds who {user} is and the state of their world. Skills hold how to do things for them. History \
holds what happened. Put each lesson in exactly one place.
"""



def learning_guidance(who: str | None = None) -> str:
    """LEARNING_GUIDANCE with the user's name in it."""
    return user_profile.fill(LEARNING_GUIDANCE, who)

# ---- tool schemas (Anthropic tool format, strict) ---------------------------------------------------
# Every field is required (empty string or 0 where it does not apply) to stay inside the API's
# limit on optional parameters across strict tools.
_SECTION = {"type": "string", "enum": list(SECTIONS),
            "description": "user = who the user is, preferences, routines; people = people they mention; "
                           "projects = their projects and commitments; tools = how their tools, accounts and services "
                           "are to be used, what failed and what worked; nova = your own lessons."}

MEMORY_TOOLS: list[dict] = [
    {
        "name": "memory_add",
        "description": (
            "Save one short durable fact to long-term memory (loaded into every future conversation). "
            "Use for facts the user states or corrections they make that apply beyond this task. \"Remember that "
            "X\" or \"remember my ...\" is a fact to save here at once (a date in it does not make it a reminder; "
            "save it and say so in a few words, without offering a reminder or asking anything). Keep it "
            "one declarative sentence or two. If the section is full the result lists its entries: "
            "merge or remove stale ones, then add again. Procedures go in a skill, not memory."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"section": _SECTION,
                           "entry": {"type": "string", "description": "The fact to remember."}},
            "required": ["section", "entry"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_replace",
        "description": (
            "Rewrite one memory entry: the whole entry that contains old_text becomes new_entry. Use "
            "to correct an outdated fact, or to merge several entries into one when a section is full "
            "(replace one with the merged text, then remove the others)."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "section": _SECTION,
                "old_text": {"type": "string",
                             "description": "A short unique part of the entry to rewrite, copied from it."},
                "new_entry": {"type": "string", "description": "The full new text of the entry."},
            },
            "required": ["section", "old_text", "new_entry"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_remove",
        "description": "Delete one memory entry that is wrong, stale or no longer wanted.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "section": _SECTION,
                "old_text": {"type": "string",
                             "description": "A short unique part of the entry to delete, copied from it."},
            },
            "required": ["section", "old_text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_history",
        "description": (
            "Search or read past conversations with the user (full-text search over every message and "
            "conversation summary). Use when they refer to something from before, or when earlier "
            "context would help. Shapes: query only = search all conversations; session_id only "
            "(query empty) = read that conversation; both = search inside that conversation. Results "
            "are the stored messages, newest first among equal matches."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string",
                          "description": "Keywords or a \"quoted phrase\". Empty string to read a session."},
                "session_id": {"type": "integer",
                               "description": "A conversation id from earlier results, or 0 for all."},
                "around_message_id": {"type": "integer",
                                      "description": ("A message id from earlier results (the number in "
                                                      "[brackets]) to read the few messages around it, or 0. "
                                                      "When set, query is ignored.")},
            },
            "required": ["query", "session_id", "around_message_id"],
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


def _clip(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 3] + "..."


def _format_hits(hits: list[dict]) -> str:
    lines = []
    for h in hits:
        title = h.get("session_title") or "untitled conversation"
        who = "summary" if h["role"] == "summary" else (user_profile.fill("{User}") if h["role"] == "user" else h["role"])
        lines.append(f"- [session {h['session_id']}, {h['ts'][:16].replace('T', ' ')}, {title}] "
                     f"{who}: {_clip(h['snippet'], 300)}")
    return "\n".join(lines)


def _read_session(store, sid: int, max_chars: int = 12000, around: int = 0) -> str:
    """A whole conversation, every part of it when compaction split it, so either part's id reads
    the same thing. With around (a message id): only the messages around that one."""
    window = store.messages_around(around) if around and hasattr(store, "messages_around") else None
    if around and not window:
        return f"No message with id {around}."
    if window:
        sid = window[0]["session_id"]
    sess = store.get_session(sid) if hasattr(store, "get_session") else None
    if not sess:
        return f"No conversation with id {sid}."
    ids = store.lineage(sid) if hasattr(store, "lineage") else [sid]
    parts = [store.get_session(i) or {} for i in ids] if len(ids) > 1 else [sess]
    first = parts[0] or sess
    head = (f"Conversation {sid}: {sess.get('title') or 'untitled'} "
            f"(started {(first.get('started_at') or sess['started_at'])[:16].replace('T', ' ')})")
    if len(ids) > 1:
        head += (f"\nOne conversation in {len(ids)} parts (sessions {', '.join(map(str, ids))}), "
                 "split when it grew long; read as one.")
    summaries = [p["summary"] for p in parts if p.get("summary")]
    if summaries:
        head += "\nSummary: " + " ".join(summaries)
    if window:
        head += f"\nMessages around [{around}]:"
    lines = []
    for m in window or (store.lineage_messages(sid) if hasattr(store, "lineage_messages")
                        else store.session_messages(sid)):
        if m["role"] == "tool":
            continue
        who = user_profile.fill("{User}") if m["role"] == "user" else ("Nova" if m["role"] == "nova" else "event")
        lines.append(f"[{m['id']}] {who}: {_clip(m['text'], 1200)}")
    body = "\n".join(lines)
    if len(body) > max_chars:  # keep the start and the end, where decisions usually are
        body = body[: max_chars // 3] + "\n... (middle omitted) ...\n" + body[-(max_chars * 2 // 3):]
    return head + "\n" + body


def run_memory_tool(name: str, inp: dict, memory: Memory, skills, store) -> str | list:
    """Executes one of MEMORY_TOOLS or SKILL_TOOLS and returns the tool result text."""
    inp = inp or {}
    try:
        if name == "memory_add":
            return memory.add(inp.get("section", ""), inp.get("entry", ""))
        if name == "memory_replace":
            return memory.replace(inp.get("section", ""), inp.get("old_text", ""), inp.get("new_entry", ""))
        if name == "memory_remove":
            return memory.remove(inp.get("section", ""), inp.get("old_text", ""))
        if name == "search_history":
            query, sid = (inp.get("query") or "").strip(), int(inp.get("session_id") or 0)
            if around := int(inp.get("around_message_id") or 0):
                return _read_session(store, sid, around=around)
            if sid and not query:
                return _read_session(store, sid)
            if not query:
                recent = store.recent_sessions(8)
                if not recent:
                    return "No past conversations yet."
                return "Recent conversations:\n" + "\n".join(
                    f"- [session {s['id']}, {s['started_at'][:16].replace('T', ' ')}] "
                    f"{s.get('title') or 'untitled'}: {_clip(s.get('summary') or '', 200)}" for s in recent)
            return history_matches(store, query, sid) or f"Nothing in past conversations matches '{query}'."
        if name == "use_skill":
            return skills.load(inp.get("name", ""))
        if name == "save_skill":
            return skills.save(inp.get("name", ""), inp.get("description", ""), inp.get("body", ""))
        if name == "improve_skill":
            return skills.patch(inp.get("name", ""), inp.get("old_text", ""), inp.get("new_text", ""))
    except Exception as e:  # a tool result, never a crash in the voice loop
        return f"That did not work: {type(e).__name__}: {e}"
    return f"Unknown tool '{name}'."


def history_matches(store, query: str, session_id: int = 0, skip: int | None = None, read_first: bool = False) -> str:
    """What search_history returns for query, or "" when nothing matches. skip: a conversation (its whole chain) left out,
    the one going on now, whose own words would match themselves. read_first: the messages around the best match follow,
    as around_message_id reads them, since a match is one line and what came of it is in the next ones."""
    hits = store.search(query, limit=8, session_id=session_id or None)
    if skip:
        here = store.lineage_root(skip)
        hits = [h for h in hits if h.get("root_id") != here]
    if not hits:
        return ""
    for h in hits:  # ids for around_message_id, and how many more matches the conversation holds
        h["session_title"] = ((h.get("session_title") or "untitled conversation")
                              + (f", message {h['message_id']}" if h.get("message_id") else "")
                              + (f", {h['matches']} matches" if (h.get("matches") or 1) > 1 else ""))
    found = (f"Past conversation matches for '{query}' (open one with session_id to read it, or "
             "around_message_id to read around one message):\n" + _format_hits(hits))
    if read_first and hits[0].get("message_id"):
        found += "\n\n" + _read_session(store, 0, around=hits[0]["message_id"])
    return found


MEMORY_TOOL_NAMES = {t["name"] for t in MEMORY_TOOLS} | {t["name"] for t in SKILL_TOOLS}
