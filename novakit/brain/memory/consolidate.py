"""Memory's daily pass (docs/design/memory.md 4.4): at most once a day, after a reflection.

Code first: unused small things fade. Then, only when there is work, one call to the background model: for a person,
place or thing whose new items add up to enough, what they add up to (a gist that covers the small ones), copies that
say the same thing, pairs that disagree, and a fresh one-line summary; and for items copied from the old notebook, the
details they were saved without (kind, who they are about, cue words, dates); and for a week, month or year that has
ended with enough in it, what was going on in it (kept on the time line with the ids it was drawn from, never as an
item that is true now), so "what was going on last spring" has an answer years later. Nothing is deleted here: covered items stay readable through what covers
them. The pass also makes the day's snapshot of the database.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any, Callable

from novakit.core import user as user_profile
from novakit.brain.memory.writer import Provenance
from novakit.brain.memory.memory import KINDS, SELF_ID, Memory, today
from novakit.brain.memory.reflect import _record
from novakit.brain.memory.reflect_prompts import ABOUT_SCHEMA, CUE_RULE
from novakit.brain.providers import wire

log = logging.getLogger("nova.memory")

DAY_KEY = "memory.consolidated"          # state: the day of the last daily pass
RAW_KEY = "memory.migrated_reviewed"     # state: the highest copied item the pass has given details to
GIST_AT = 15                             # summed importance of new items that makes an entity due
GIST_ENTITIES, GIST_ITEMS, RAW_BATCH = 3, 30, 30
MAX_TOKENS = 4000
PERIOD_MIN = {"week": 10, "month": 5, "year": 8}     # items that make a period that has ended worth a gist
PERIODS_PER_PASS, PERIOD_ITEMS = 2, 40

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
about, cue words ({cue_rule}), and the date it happened if it names one. Their text stays as it is.
periods: for each PERIOD block, what was going on in {user}'s life in that week, month or year, in two or three \
plain sentences: what happened, what changed, who mattered, with names spelled out and dates absolute. Only what its \
items say."""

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
        "periods": {"type": "array", "items": {
            "type": "object", "properties": {"period": {"type": "integer"}, "text": {"type": "string"}},
            "required": ["period", "text"], "additionalProperties": False}},
    },
    "required": ["gists", "duplicates", "changes", "summaries", "raw", "periods"],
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
    try:
        memory.snapshots.make(day)
    except Exception as e:                      # a backup that fails never stops the pass
        log.warning("memory snapshot failed: %s", type(e).__name__)
    if client_factory is not None and model:
        out.update(tidy(memory, client_factory, model))
    return out


def _work(memory: Memory) -> tuple[list[tuple[int, str, list[dict]]], list[dict]]:
    """The groups that are due ((entity id, name, items)) and the copied items still without details."""
    groups, seen = [], set()
    names = {e["id"]: e for e in memory.entities()}
    for eid in memory.gist_due(GIST_AT, GIST_ENTITIES):
        # only what may be said openly: what was told in confidence never feeds a gist or a person's summary
        items = [i for i in memory.entity_items(eid, GIST_ITEMS) if i["id"] not in seen and not i.get("private")]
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


def _periods(memory: Memory, day: str) -> list[tuple[str, str, str, list[dict]]]:
    """The weeks, months and years that have ended, have enough in them and are not on the time line yet, oldest
    first: (scale, first day, last day, items). Each item counts at the day it happened, or the day it was told. What
    was told in confidence never feeds one."""
    rows = memory.store._all(
        "SELECT id, substr(COALESCE(happens_at, created_at), 1, 10) AS d FROM memories WHERE status != 'merged' "
        "AND private = 0 AND precision != 'yearly' AND COALESCE(happens_at, created_at) < ?", (day,))
    have = {(r["scale"], r["start"]) for r in memory.store._all("SELECT scale, start FROM periods")}
    spans: dict[tuple[str, str, str], list[int]] = {}
    for r in rows:
        try:
            d = date.fromisoformat(r["d"])
        except ValueError:
            continue
        monday = d - timedelta(days=d.weekday())
        month_end = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        for span in (("week", monday.isoformat(), (monday + timedelta(days=6)).isoformat()),
                     ("month", d.replace(day=1).isoformat(), month_end.isoformat()),
                     ("year", f"{d.year}-01-01", f"{d.year}-12-31")):
            spans.setdefault(span, []).append(r["id"])
    due = sorted((end, ("week", "month", "year").index(scale), scale, start, ids)
                 for (scale, start, end), ids in spans.items()
                 if end < day and len(ids) >= PERIOD_MIN[scale] and (scale, start) not in have)
    out = []
    for end, _rank, scale, start, ids in due[:PERIODS_PER_PASS]:
        items = sorted(memory.items(ids), key=lambda i: (-i["importance"], i["id"]))[:PERIOD_ITEMS]
        out.append((scale, start, end, sorted(items, key=lambda i: ((i["happens_at"] or i["created_at"]), i["id"]))))
    return out


def tidy(memory: Memory, client_factory: Callable[[], Any], model: str) -> dict:
    """The model part of the daily pass. Applies only what refers to items it was shown."""
    with memory.by(Provenance("consolidate", source="consolidate")):
        return _tidy(memory, client_factory, model)


def _tidy(memory: Memory, client_factory: Callable[[], Any], model: str) -> dict:
    groups, raw = _work(memory)
    periods = _periods(memory, today())
    out: dict[str, Any] = {"groups": len(groups), "raw": len(raw), "periods": len(periods)}
    if not groups and not raw and not periods:
        return out
    parts = []
    for n, (_eid, label, items) in enumerate(groups, 1):
        parts.append(f"GROUP {n}: {label}\n" + "\n".join(_record(i) for i in items))
    if raw:
        parts.append("RAW (copied from the older notebook)\n" + "\n".join(_record(i) for i in raw))
    for n, (scale, start, end, items) in enumerate(periods, 1):
        parts.append(f"PERIOD {n}: the {scale} from {start} to {end}\n" + "\n".join(_record(i) for i in items))
    system = user_profile.fill(PROMPT.replace("{cue_rule}", CUE_RULE.split(":", 1)[-1].strip().rstrip(".")))
    gen = memory.forget_gen()           # something forgotten while the model reads must not come back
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
    if memory.forget_gen() != gen:
        data = _without_forgotten(memory, data, groups, raw, periods)
    out.update(apply(memory, data, groups, raw, periods))
    return out


def _without_forgotten(memory: Memory, data: dict, groups: list, raw: list, periods: list) -> dict:
    """The model's answer less what a forget made while it was reading took away: what touches the forgotten words,
    and whatever stands on an item that is gone."""
    shown = [i["id"] for _e, _l, items in groups for i in items] + [i["id"] for i in raw]
    shown += [i["id"] for *_s, items in periods for i in items]
    alive = {i["id"] for i in memory.items(shown)}

    def gone(*texts) -> bool:
        return any(memory.forgotten_words(str(t or "")) for t in texts)

    def ok_ids(*ids) -> bool:
        return all(int(x or 0) in alive for x in ids)

    out = dict(data)
    out["gists"] = [g for g in data.get("gists") or [] if not gone(g.get("text"), *(
        a.get("name") for a in g.get("about") or [])) and ok_ids(*(g.get("covers") or [0]))]
    out["duplicates"] = [d for d in data.get("duplicates") or [] if ok_ids(d.get("keep"), d.get("drop"))]
    out["changes"] = [c for c in data.get("changes") or [] if ok_ids(c.get("older"), c.get("newer"))]
    out["summaries"] = [x for x in data.get("summaries") or [] if not gone(x.get("summary"))]
    out["raw"] = [r for r in data.get("raw") or [] if ok_ids(r.get("id")) and not gone(r.get("cues"), *(
        a.get("name") for a in r.get("about") or []))]
    out["periods"] = [p for p in data.get("periods") or [] if not gone(p.get("text"))]
    return out


def apply(memory: Memory, data: dict, groups: list, raw: list[dict], periods: list | tuple = ()) -> dict:
    shown = {i["id"]: i for _e, _l, items in groups for i in items}
    day = today()
    res = {"gists": 0, "merged": 0, "changes": 0, "summaries": 0, "details": 0, "periods": 0}
    for p in data.get("periods") or []:
        n = int(p.get("period") or 0)
        if not 1 <= n <= len(periods) or not (p.get("text") or "").strip():
            continue
        scale, start, end, items = periods[n - 1]
        if not memory.keep_period(scale, start, end, p["text"], [i["id"] for i in items]):
            continue
        res["periods"] += 1
    for g in data.get("gists") or []:
        covers = [i for i in dict.fromkeys(int(x) for x in g.get("covers") or [] if int(x) in shown)
                  if not (shown[i]["kind"] == "event" and (shown[i]["happens_at"] or "")[:10] >= day)]
        if len(covers) < 2:
            continue
        try:
            sources = [s for i in covers for s in json.loads(shown[i]["source_messages"] or "[]")]
            gid = memory.remember(g.get("text") or "", kind=g.get("kind") or "fact",
                                  about=g.get("about") or None, importance=g.get("importance") or 3, source="consolidate",
                                  messages=sources[:40], private=any(shown[i].get("private") for i in covers))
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
    for n, (eid, _label, items) in enumerate(groups, 1):
        # a summary is shown openly, so one written over items told in confidence is not kept
        memory.consolidated(eid, None if any(i.get("private") for i in items) else said.get(n) or None)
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
