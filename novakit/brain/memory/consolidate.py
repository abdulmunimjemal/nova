"""Memory's daily pass (docs/design/memory.md 4.4): at most once a day, after a reflection.

Code first: unused small things fade. Then, only when there is work, one call to the background model: for a person,
place or thing whose new items add up to enough, what they add up to (a gist that covers the small ones), copies that
say the same thing, pairs that disagree, and a fresh one-line summary; and for items copied from the old notebook, the
details they were saved without (kind, who they are about, cue words, dates). Nothing is deleted here: covered items
stay readable through what covers them.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

from novakit.core import user as user_profile
from novakit.brain.memory.memory import KINDS, SELF_ID, Memory, today
from novakit.brain.memory.reflect import ABOUT_SCHEMA, CUE_RULE, _record
from novakit.brain.providers import wire

log = logging.getLogger("nova.memory")

DAY_KEY = "memory.consolidated"          # state: the day of the last daily pass
RAW_KEY = "memory.migrated_reviewed"     # state: the highest copied item the pass has given details to
GIST_AT = 15                             # summed importance of new items that makes an entity due
GIST_ENTITIES, GIST_ITEMS, RAW_BATCH = 3, 30, 30
MAX_TOKENS = 4000

PROMPT = """\
You tidy Nova's memory of {user} once a day, the way sleep turns a day's small moments into lasting knowledge. You get \
groups of remembered items, each group about one person, place or thing in {user}'s life (or {user} themselves), \
oldest first, with ids and dates. Use only what the items say; never invent.

gists: something lasting that two or more items add up to (a habit, a plan under way, a change in their life, how \
they feel about something over time), as one plain sentence with names spelled out and dates absolute, with the ids \
it comes from under covers. Covered items stay readable but stop coming up on their own, so cover only items whose \
point the gist keeps; never cover an event still ahead or a detail that matters on its own (a name, a date, a number). \
Few or none is fine.
duplicates: two items that say the same thing; keep the fuller one.
changes: two items that cannot both be true now; the older id and the newer one that holds now.
summaries: for each group except {user} themselves, one short line on who or what it is to {user} now and what \
matters most about it at present, under 120 characters.
raw: items marked raw were copied from an older notebook without details. For each, its kind, who or what it is \
about, cue words ({cue_rule}), and the date it happened if it names one. Their text stays as it is."""

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "gists": {"type": "array", "items": {
            "type": "object",
            "properties": {"text": {"type": "string"}, "kind": {"type": "string", "enum": list(KINDS)},
                           "importance": {"type": "integer", "enum": [1, 2, 3, 4, 5]}, "about": ABOUT_SCHEMA,
                           "covers": {"type": "array", "items": {"type": "integer"}}},
            "required": ["text", "kind", "importance", "about", "covers"], "additionalProperties": False}},
        "duplicates": {"type": "array", "items": {
            "type": "object", "properties": {"keep": {"type": "integer"}, "drop": {"type": "integer"}},
            "required": ["keep", "drop"], "additionalProperties": False}},
        "changes": {"type": "array", "items": {
            "type": "object", "properties": {"older": {"type": "integer"}, "newer": {"type": "integer"}},
            "required": ["older", "newer"], "additionalProperties": False}},
        "summaries": {"type": "array", "items": {
            "type": "object", "properties": {"group": {"type": "integer"}, "summary": {"type": "string"}},
            "required": ["group", "summary"], "additionalProperties": False}},
        "raw": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "integer"}, "kind": {"type": "string", "enum": list(KINDS)},
                           "about": ABOUT_SCHEMA, "cues": {"type": "string"},
                           "happens_at": {"type": "string", "description": "ISO date, or empty."}},
            "required": ["id", "kind", "about", "cues", "happens_at"], "additionalProperties": False}},
    },
    "required": ["gists", "duplicates", "changes", "summaries", "raw"],
    "additionalProperties": False,
}


def consolidate_if_due(memory: Memory, client_factory: Callable[[], Any] | None = None,
                       model: str | None = None) -> dict | None:
    """The daily pass, at most once a day. None when it already ran today. Without a client only the fading runs."""
    store, day = memory.store, today()
    with store.transaction():
        if store.get_state(DAY_KEY) == day:
            return None
        store.set_state(DAY_KEY, day)
    out: dict[str, Any] = {"day": day, "faded": memory.fade(day)}
    if client_factory is not None and model:
        out.update(tidy(memory, client_factory, model))
    return out


def _work(memory: Memory) -> tuple[list[tuple[int, str, list[dict]]], list[dict]]:
    """The groups that are due ((entity id, name, items)) and the copied items still without details."""
    groups, seen = [], set()
    names = {e["id"]: e for e in memory.entities()}
    for eid in memory.gist_due(GIST_AT, GIST_ENTITIES):
        items = [i for i in memory.entity_items(eid, GIST_ITEMS) if i["id"] not in seen]
        seen |= {i["id"] for i in items}
        e = names.get(eid) or {}
        label = user_profile.fill("{user} themselves") if eid == SELF_ID else (
            e.get("name", "") + (f" ({e['relation']})" if e.get("relation") else ""))
        if items:
            groups.append((eid, label, items))
    done = int(memory.store.get_state(RAW_KEY) or 0)
    raw = memory.items([r["id"] for r in memory.store._all(
        "SELECT id FROM memories WHERE source = 'migrated' AND status = 'live' AND id > ? ORDER BY id LIMIT ?",
        (done, RAW_BATCH))])
    return groups, raw


def tidy(memory: Memory, client_factory: Callable[[], Any], model: str) -> dict:
    """The model part of the daily pass. Applies only what refers to items it was shown."""
    groups, raw = _work(memory)
    out: dict[str, Any] = {"groups": len(groups), "raw": len(raw)}
    if not groups and not raw:
        return out
    parts = []
    for n, (_eid, label, items) in enumerate(groups, 1):
        parts.append(f"GROUP {n}: {label}\n" + "\n".join(_record(i) for i in items))
    if raw:
        parts.append("RAW (copied from the older notebook)\n" + "\n".join(_record(i) for i in raw))
    system = user_profile.fill(PROMPT.replace("{cue_rule}", CUE_RULE.split(":", 1)[-1].strip().rstrip(".")))
    try:
        resp = client_factory().messages.create(
            model=model, max_tokens=MAX_TOKENS, system=system,
            messages=[{"role": "user", "content": f"Today is {today()}.\n\n" + "\n\n".join(parts)}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}})
        out["usage"] = wire.usage_line(getattr(resp, "usage", None))
        text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), "")
        data = wire.loads_json(text) or {}
    except Exception as e:
        out["error"] = type(e).__name__
        log.warning("memory's daily pass failed: %s", out["error"])
        return out
    out.update(apply(memory, data, groups, raw))
    return out


def apply(memory: Memory, data: dict, groups: list, raw: list[dict]) -> dict:
    shown = {i["id"]: i for _e, _l, items in groups for i in items}
    day = today()
    res = {"gists": 0, "merged": 0, "changes": 0, "summaries": 0, "details": 0}
    for g in data.get("gists") or []:
        covers = [i for i in dict.fromkeys(int(x) for x in g.get("covers") or [] if int(x) in shown)
                  if not (shown[i]["kind"] == "event" and (shown[i]["happens_at"] or "")[:10] >= day)]
        if len(covers) < 2:
            continue
        try:
            sources = [s for i in covers for s in json.loads(shown[i]["source_messages"] or "[]")]
            gid = memory.remember(g.get("text") or "", kind=g.get("kind") or "fact",
                                  about=g.get("about") or None, importance=g.get("importance") or 3, source="consolidate",
                                  messages=sources[:40])
        except ValueError as e:
            log.info("gist not saved: %s", e)
            continue
        res["gists"] += 1
        res["merged"] += memory.merge(covers, gid)
    def same_thing(a: dict, b: dict) -> bool:
        # one item can stand for or replace another only of its own kind, and, beyond the person themselves, about
        # one of the same people, places or things; a change to what is about only the person was settled when it
        # was learned, with their words
        return a["kind"] == b["kind"] and bool({x["id"] for x in a["about"]} & {x["id"] for x in b["about"]} - {SELF_ID})

    for d in data.get("duplicates") or []:
        keep, drop = int(d.get("keep") or 0), int(d.get("drop") or 0)
        if keep in shown and drop in shown and keep != drop and (
                shown[keep]["kind"] == shown[drop]["kind"]):
            res["merged"] += memory.merge([drop], keep)
    for c in data.get("changes") or []:
        old, new = int(c.get("older") or 0), int(c.get("newer") or 0)
        if old in shown and new in shown and shown[old]["created_at"] <= shown[new]["created_at"] and same_thing(
                shown[old], shown[new]):
            res["changes"] += memory.supersede(old, new, "change", source="consolidate")
    said = {int(s.get("group") or 0): s.get("summary") or "" for s in data.get("summaries") or []}
    for n, (eid, _label, _items) in enumerate(groups, 1):
        memory.consolidated(eid, said.get(n) or None)
        res["summaries"] += bool(said.get(n)) and eid != SELF_ID
    raw_ids = {i["id"]: i for i in raw}
    for r in data.get("raw") or []:
        it = raw_ids.get(int(r.get("id") or 0))
        if not it or it["status"] != "live":
            continue
        try:
            memory.relate(it["id"], "refine", it["text"], source="consolidate", kind=r.get("kind"),
                          cues=r.get("cues") or "", happens_at=r.get("happens_at") or "",
                          about=r.get("about") or None)
            res["details"] += 1
        except ValueError:
            continue
    if raw:
        memory.store.set_state(RAW_KEY, max(raw_ids))
    return res
