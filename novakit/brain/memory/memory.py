"""What Nova knows about the person, plus the learning guidance and memory/skill tools.

Memory items live in Nova's database (tables memories, entities, memory_entities, memories_fts, memory_log; design in
docs/design/memory.md). Each item is one or two dated sentences of one kind (fact, preference, opinion, event,
procedure), linked to the people, places and things it is about. Every change is logged, so any edit (including the
background learning step's) can be reviewed; a forgotten item leaves no text behind. The memory of an older Nova, one
markdown file per section, is moved in once, with a copy kept and the files left as they were.

Portions adapted from Hermes Agent, Copyright (c) 2025 Nous Research, MIT License
(tools/memory_tool.py, tools/memory_tool_store.py, tools/threat_patterns.py,
agent/prompt_builder.py, tools/session_search_tool.py): the entry format and delimiter,
the char budget and "section full" messages, tolerant old_text matching with closest-entry
hints, the injection scan for anything that enters the system prompt, and the guidance text.

The parts live beside this file (items, render, write, forget, recall, legacy, tools); Memory is made of their
mixins, and every name they define is still importable from here.
"""
from __future__ import annotations

import threading
from pathlib import Path

from novakit.core import paths
from novakit.core import store as store_mod
from novakit.brain.memory.threats import _THREATS, threat_reason  # noqa: F401  (named here for older callers)
from novakit.brain.memory.snapshots import Snapshots
from novakit.brain.memory.words import WordsRegistry
from novakit.brain.memory.writer import MemoryWriter, Provenance  # noqa: F401
from novakit.brain.memory.render import DATE_MARK, _MARK_BODY, _MONTH, _STORED_DATE, _clip, _dated, _day_or_none, _from, _numbered, _plus_days, _row, _said, _shortest, _size, _span, _start, _status, _th, calendar_words, human_day, in_order, next_yearly, relative_day, render_item, said_on, strip_date_mark, today  # noqa: F401,E501
from novakit.brain.memory.items import COMING_DAYS, CORE_SHOWN, DEFAULT_HALF_LIFE, ENTITY_TYPES, FADE_BELOW, FOLLOW_UP_DAYS, FOLLOW_UP_MAX, INDEX_KEY, INDEX_VERSION, ItemsMixin, KINDS, MAX_ENTRY_CHARS, MAX_HALF_LIFE, PACK_CHARS, PACK_CUT, PACK_ITEMS, PRECISIONS, ROLES, SECTIONS, SELF_ID, _MATCH_FOLD, _json_list, _norm, closest_entries, find_entry, scan_text  # noqa: F401,E501
from novakit.brain.memory.write import WriteMixin  # noqa: F401,E501
from novakit.brain.memory.forget import FORGET_GEN_KEY, ForgetMixin, Talk, _MemoryText, _PastTalk, _SettingsRules, _marks, default_stores  # noqa: F401,E501
from novakit.brain.memory.recall import ACTIVE_TOKENS, FADED_MARGIN, LET_GO, PACK_COVER, RecallMixin, SHARES, recall_context  # noqa: F401,E501
from novakit.brain.memory.recall_history import LOOSE_CUT, NOTHING_MORE, _RARE, _format_hits, _read_session, _recent, day_of, history_matches, lately_block, rare_words  # noqa: F401,E501
from novakit.brain.memory.legacy import DEFAULT_LIMIT, ENTRY_DELIMITER, LegacyMixin, MIGRATED_KEY, SECTION_TITLES, _KEPT_LINE, _render_entry, section_title  # noqa: F401,E501
from novakit.brain.memory.tools import LEARNING_GUIDANCE, MEMORY_TOOLS, MEMORY_TOOL_NAMES, SKILL_TOOLS, _SKILL_NAME, forget_tool, learning_guidance, recall_tool, remember_tool, run_memory_tool  # noqa: F401,E501


class Memory(ItemsMixin, WriteMixin, ForgetMixin, RecallMixin, LegacyMixin):
    """What Nova knows about the person: dated memory items in the database (store.memories), linked to the people,
    places and things they are about (store.entities). Five kinds: fact, preference, opinion, event, procedure. A change
    in the world ends the old item (valid_until, superseded_by) and starts a new one, so the past stays known. Every
    change is logged (store.memory_log); a forgotten item leaves no text behind.

    The section API (entries, add, replace, remove, keep_line, as_dict) is a view over the items for the callers that
    still think in today's five sections (agents sync, the delegate's last-run line, the window)."""

    def __init__(self, dir: str | Path | None = None, limits: dict[str, int] | None = None, store=None):
        self.dir = Path(dir) if dir else paths.DATA / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store = store if store is not None else store_mod.Store(self.dir.parent / "nova.db")
        self.limits = {s: DEFAULT_LIMIT for s in SECTIONS}
        self.limits.update(limits or {})
        self._lock = threading.RLock()
        self.active_ids: set[int] = set()       # what the last active block showed (the recall pack leaves it out)
        self._mark_key: bytes | None = None
        self._registry: WordsRegistry | None = None
        self.writer = MemoryWriter(self.dir.parent / ".memory-write.lock")        # one writer, across threads and processes
        self._migrate_schema()
        self._ensure_self()
        try:                                    # deleted text is zeroed in the file, not left in free pages
            self.store._exec("PRAGMA secure_delete = ON")
        except Exception:
            pass
        self.migration = self._migrate_files()
        self._reindex_once()

    @property
    def snapshots(self) -> Snapshots:
        """The rolling copies of the database (7 daily, 12 monthly), made by the daily pass."""
        return Snapshots(self.store.path, self.dir.parent / "snapshots", self.writer)
