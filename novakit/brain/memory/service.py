"""MemoryService: the one door to memory for the rest of Nova.

Reads: the active block (stable for a conversation, so the prompt cache holds) and the recall pack for one request (no
model call, a few ms, safe on the hot path). Writes: remember, change, pin, forget, learn and consolidate, each with a
Provenance that says who asked. Whether a turn may write is ToolPolicy's call before a tool runs, not checked again
here. Every write goes through the memory's one writer (writer.py).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from novakit.brain.memory import consolidate, reflect
from novakit.brain.memory.memory import Memory
from novakit.brain.memory.recall import recall_context
from novakit.brain.memory.writer import Provenance  # noqa: F401  (callers take it from here)


@dataclass(frozen=True)
class Fact:
    """What to keep. In a change, a field left empty keeps what the item had."""
    text: str
    kind: str = ""
    about: tuple[dict, ...] = ()
    importance: int = 0
    happens_at: str = ""
    ends_at: str = ""
    precision: str = ""
    valid_from: str = ""
    cues: str = ""
    private: bool = False
    pinned: bool = False


@dataclass(frozen=True)
class ForgetRequest:
    ids: tuple[int, ...] = ()
    words: tuple[str, ...] = ()
    sessions: tuple[int, ...] = ()
    holders: tuple = ()                 # more places holding the words now (the conversation in memory)


@dataclass
class ForgetReport:
    items: int
    stores: dict[str, int] = field(default_factory=dict)


class MemoryService:
    def __init__(self, memory: Memory, store=None):
        self.memory = memory
        self.store = store if store is not None else memory.store

    # ---- reads
    def active_block(self, budget_tokens: int | None = None, skip: int | None = None) -> str:
        return self.memory.active_block(skip, budget_tokens)

    def recall(self, words: str, look=(), past: bool = False, skip: int | None = None) -> str:
        return recall_context(self.memory, self.store, words, look, past, skip)

    # ---- writes
    def remember(self, fact: Fact, by: Provenance) -> int:
        with self.memory.by(by):
            return self.memory.remember(fact.text, kind=fact.kind or "fact", about=list(fact.about) or None,
                                        importance=fact.importance or 3, happens_at=fact.happens_at, cues=fact.cues,
                                        pinned=fact.pinned, source=by.source, ends_at=fact.ends_at,
                                        session=by.session_id, messages=list(by.message_ids), precision=fact.precision,
                                        valid_from=fact.valid_from, private=fact.private)

    def change(self, target: int, fact: Fact, by: Provenance, relation: str = "change") -> int:
        """relation: change (the world changed), correct (it was wrong) or refine (more detail)."""
        with self.memory.by(by):
            given = {"kind": fact.kind, "about": list(fact.about), "importance": fact.importance,
                     "happens_at": fact.happens_at, "ends_at": fact.ends_at, "precision": fact.precision,
                     "valid_from": fact.valid_from, "cues": fact.cues, "private": fact.private,
                     "session": by.session_id, "messages": list(by.message_ids)}
            return self.memory.relate(target, relation, fact.text, source=by.source,
                                      **{k: v for k, v in given.items() if v})

    def pin(self, mid: int, on: bool, by: Provenance) -> bool:
        with self.memory.by(by):
            return self.memory.pin(mid, on, source=by.source)

    def forget(self, what: ForgetRequest, by: Provenance) -> ForgetReport:
        with self.memory.by(by):
            before = self.memory.words.audit(what.words) if what.words else {}
            n = self.memory.forget(list(what.ids), by.source, words=list(what.words), sessions=list(what.sessions),
                                   holders=list(what.holders))
            return ForgetReport(n, {k: v for k, v in before.items() if v})

    def learn(self, session_id: int, skills, client_factory: Callable[[], Any], settings=None) -> dict:
        """The learning step over one finished conversation (reflect)."""
        with self.memory.by(Provenance("reflect", session_id=session_id, source="reflect")):
            return reflect.reflect(self.store, self.memory, skills, client_factory, session_id, settings=settings)

    def consolidate(self, client_factory: Callable[[], Any], model: str) -> dict | None:
        """The daily pass (gists, duplicates, summaries, fading), at most once a day."""
        with self.memory.by(Provenance("consolidate", source="consolidate")):
            return consolidate.consolidate_if_due(self.memory, client_factory, model)
