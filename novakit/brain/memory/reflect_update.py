"""Checking whether a new memory replaces an older one, and rewriting what still names something forgotten."""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from typing import Any
from novakit.core import user as user_profile
from novakit.brain.memory.memory import Memory, scan_text, strip_date_mark
from novakit.brain.providers import wire
from novakit.brain.memory.reflect_prompts import (
    FORGET_REST_PROMPT,
    FORGET_REST_SCHEMA,
    UPDATE_PROMPT,
    UPDATE_SCHEMA,
)
import json
from novakit.core import store as store_mod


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


FORGET_REST_MAX = 8


def forget_rest(memory: Memory, client, model: str, forgotten: list[dict], session_id: int) -> dict:
    """After a forget, the items that still mention what went (a new home "moved there from" the forgotten city, which
    the learning step did not see): one small call rewrites or forgets them, then the words are forgotten again, so
    the conversations and names they kept alive go too. No such item, no call."""
    words = list(dict.fromkeys(w for f in forgotten for w in f.get("words") or []))
    what = "; ".join(str(f.get("what") or "") for f in forgotten if f.get("what"))
    rest = [it for it in memory.items(memory.holding(words)) if it["status"] != "merged"][:FORGET_REST_MAX] \
        if words else []
    out: dict[str, Any] = {"asked": len(rest), "rewritten": [], "forgotten": []}
    if not rest:
        return out
    try:
        resp = client.messages.create(
            model=model, max_tokens=1200, system=user_profile.fill(FORGET_REST_PROMPT),
            messages=[{"role": "user", "content": f"FORGOTTEN: {what}\nWORDS THAT PICK IT OUT: {', '.join(words)}\n\n"
                       + "\n".join(_record(it) for it in rest)}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": FORGET_REST_SCHEMA}})
        out["usage"] = wire.usage_line(getattr(resp, "usage", None))
        text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), "")
        data = wire.loads_json(text) or {}
    except Exception as e:
        out["error"] = type(e).__name__
        return out
    ids = {it["id"] for it in rest}
    for x in data.get("items") or []:
        mid = int(x.get("id") or 0)
        if mid not in ids:
            continue
        if x.get("action") == "forget" and memory.forget([mid], source="reflect", words=words):
            out["forgotten"].append(mid)
        elif x.get("action") == "rewrite" and memory.scrub(mid, strip_date_mark(str(x.get("text") or "")), words):
            out["rewritten"].append(mid)
    if out["forgotten"] or out["rewritten"]:
        memory.forget([], source="reflect", words=words, sessions=[session_id])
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


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 3] + "..."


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
