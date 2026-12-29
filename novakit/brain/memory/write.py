"""Writing memory: new items, changes, corrections, gists, follow-ups and fading."""

from __future__ import annotations

import json
from datetime import datetime

from novakit.core import store as store_mod
from novakit.brain.memory.items import (FADE_BELOW, FOLLOW_UP_DAYS, FOLLOW_UP_MAX, KINDS, MAX_ENTRY_CHARS,
                                        MAX_HALF_LIFE, PRECISIONS, SECTIONS, SELF_ID, _norm, scan_text)
from novakit.brain.memory.render import _day_or_none, _plus_days, strip_date_mark, today
from novakit.brain.memory import words as words_mod
from novakit.brain.memory.writer import writes


class WriteMixin:
    """The part of Memory that writes items."""

    # ---- writing -------------------------------------------------------------------------------
    @writes
    def remember(self, text: str, kind: str = "fact", about: list[dict] | None = None, importance: int = 2,
                 happens_at: str = "", cues: str = "", pinned: bool = False, source: str = "said", ends_at: str = "",
                 session: int | None = None, messages: list[int] | None = None, precision: str = "",
                 valid_from: str = "", section: str = "", key: str | None = None, private: bool = False) -> int:
        """Saves one item and returns its id. An item that says what a current one already says is that one (its id
        comes back). Raises ValueError with a plain reason when the text is empty, too long or unsafe."""
        text = strip_date_mark(text)
        if not text:
            raise ValueError("Nothing saved: the text is empty.")
        if len(text) > MAX_ENTRY_CHARS:
            raise ValueError(f"Nothing saved: the text is {len(text)} chars; keep one memory under "
                             f"{MAX_ENTRY_CHARS} chars. Procedures with steps belong in a skill.")
        if why := scan_text(text):
            raise ValueError(why)
        kind = kind if kind in KINDS else "fact"
        importance = max(1, min(5, int(importance or 2)))
        if (by := self.writer.provenance()) is not None:     # where it came from, when the caller did not say
            session = session if session is not None else by.session_id
            messages = messages if messages else list(by.message_ids)
        with self.store.transaction():
            same = self._same_as(text)
            if same:
                return same
            now = store_mod.now_iso()
            when = _day_or_none(happens_at, keep_time=True)
            end = _day_or_none(ends_at) if kind == "event" and when else None
            end = end if end and end > when[:10] else None
            # a dated event that is more than a passing mention, told before it happened, in the person's own words:
            # worth asking about once it has happened (one told afterwards has been told already)
            follow = ("open" if kind == "event" and when and when[:10] >= now[:10] and importance >= 2
                      and precision != "yearly" and source in ("said", "reflect") else "")
            mid = self.store._exec(
                "INSERT INTO memories(kind, text, cues, importance, pinned, happens_at, precision, valid_from, status, "
                "half_life_days, last_used_at, uses, key, source, source_session, source_messages, section, created_at, "
                "updated_at, follow_up, ends_at, private, origin) VALUES (?,?,?,?,?,?,?,?,'live',?,?,0,?,?,?,?,?,?,?,?,?,?,?)",
                (kind, text, " ".join(str(cues or "").split())[:300], importance, 1 if pinned else 0,
                 when, precision if precision in PRECISIONS else "",
                 _day_or_none(valid_from), None if pinned else self.half_life(importance), now, key, source, session,
                 json.dumps(list(messages or [])), section if section in SECTIONS else "", now, now, follow, end,
                 1 if private else 0, self._origin())).lastrowid
            self._link(mid, about)
            self._index(mid)
            self._log("add", mid, None, text, source)
        return mid

    def _same_as(self, text: str) -> int | None:
        """The current item that says exactly this (case, spaces, quotes and dashes folded), if any."""
        want, n = _norm(text), len(text)
        row = next((r for r in self.store._all(
            "SELECT id, text FROM memories WHERE status = 'live' AND valid_until IS NULL AND length(text) BETWEEN ? AND ?",
            (n // 2, n * 2 + 8)) if _norm(r["text"]) == want), None)
        return row["id"] if row else None

    @writes
    def relate(self, target: int, relation: str, text: str, source: str = "said", **fields) -> int:
        """New information about a known item. refine: the same thing in more detail, rewritten in place. correct: it was
        wrong, rewritten in place (the old text stays only in the log). change: the world changed, so the old item ends
        (valid_until, superseded_by) and a new one starts (valid_from); returns the new id."""
        old = self.item(target)
        if old is None:
            raise ValueError(f"No memory with id {target}.")
        text = strip_date_mark(text)
        if not text:
            raise ValueError("Nothing changed: the new text is empty.")
        if why := scan_text(text):
            raise ValueError(why)
        if relation == "change":
            seen = {old["id"]}   # a change told against an older version goes to the version of it that holds now
            while old["valid_until"] and (nid := old.get("superseded_by") or old.get("merged_into")) not in seen:
                nxt = self.item(nid) if nid else None
                if nxt is None or nxt["kind"] != old["kind"]:     # ended by news of another kind: not a version
                    break
                seen.add(nxt["id"])
                old = nxt
            if old["valid_until"]:
                raise ValueError(f"Nothing changed: memory {target} already ended on {old['valid_until'][:10]}.")
            with self.store.transaction():
                return self._change(old, text, source, fields)
        if relation not in ("refine", "correct"):
            raise ValueError(f"Unknown relation '{relation}'.")
        with self.store.transaction():
            sets, args = ["text = ?", "updated_at = ?"], [text, store_mod.now_iso()]
            if fields.get("kind") in KINDS:
                sets.append("kind = ?")
                args.append(fields["kind"])
            if fields.get("cues"):
                sets.append("cues = ?")
                args.append(" ".join(str(fields["cues"]).split())[:300])
            if fields.get("happens_at"):
                sets.append("happens_at = ?")
                args.append(_day_or_none(fields["happens_at"], keep_time=True))
            if _day_or_none(fields.get("ends_at")):
                sets.append("ends_at = ?")
                args.append(_day_or_none(fields["ends_at"]))
            if _day_or_none(fields.get("valid_from")):
                sets.append("valid_from = ?")
                args.append(_day_or_none(fields["valid_from"]))
            if fields.get("private"):
                sets.append("private = 1")
            if fields.get("importance"):
                imp = max(1, min(5, int(fields["importance"])))
                sets += ["importance = ?", "half_life_days = ?"]
                args += [imp, None if old["pinned"] else self.half_life(max(imp, old["importance"]))]
            self.store._exec(f"UPDATE memories SET {', '.join(sets)} WHERE id = ?", args + [target])
            self._unlink_dropped(old, text)
            self._link(target, fields.get("about"))
            self._index(target)
            self._log(relation, target, old["text"], text, source)
        if source in ("said", "reflect"):
            self.set_follow_up(target, "closed")     # news of it after its day: nothing left to ask
        return target

    def _change(self, old: dict, text: str, source: str, fields: dict) -> int:
        target = old["id"]
        kind = fields.get("kind") or old["kind"]
        if old["kind"] != "event" and kind != old["kind"]:
            # a new version of a lasting thing (where they live, a view) stays that kind of thing: a day given for it
            # is when it began, not an event's day
            kind = old["kind"]
            fields = dict(fields, valid_from=fields.get("valid_from") or fields.get("happens_at") or "",
                          happens_at="", ends_at="")
        ended = _day_or_none(fields.get("valid_from")) or today()
        self.store._exec("UPDATE memories SET key = NULL WHERE id = ?", (target,))      # the new item takes it over
        # the new item keeps the old one's people, places and things only where it still names them: the city
        # left behind is not what the new home is about
        about = [{"id": a["id"], "type": a["type"], "name": a["name"], "role": a["role"]} for a in old["about"]
                 if a["type"] == "self" or len(a["name"] or "") < 3
                 or self.holding_text([a["name"], *(a.get("aliases") or [])], text)]
        # someone the change names again, with a new relation (a partner who is now an ex), is the same person: the
        # relation moves with the change rather than splitting them in two
        olds = {_norm(x): a for a in old["about"] if a["type"] != "self" for x in [a["name"], *(a.get("aliases") or [])]}
        given = []
        for a in fields.get("about") or []:
            e = olds.get(_norm(str(a.get("name") or "")))
            rel = " ".join(str(a.get("relation") or "").split())[:60]
            if e and rel and _norm(rel) != _norm(e.get("relation") or ""):
                self.store._exec("UPDATE entities SET relation = ?, updated_at = ? WHERE id = ?",
                                 (rel, store_mod.now_iso(), e["id"]))
            given.append({"id": e["id"], "type": e["type"], "name": e["name"], "role": a.get("role")} if e else a)
        fields = dict(fields, about=given)
        # news of how an event went, after its day and with no day of its own, is about that same day
        past = old["kind"] == "event" and old["happens_at"] and old["happens_at"][:10] <= today()
        keep_day = past and kind == "event" and not fields.get("happens_at")
        new = self.remember(text, kind=kind, about=about + list(fields.get("about") or []),
                            importance=fields.get("importance") or old["importance"],
                            happens_at=fields.get("happens_at") or (old["happens_at"] if keep_day else ""),
                            cues=fields.get("cues") or old["cues"],
                            ends_at=fields.get("ends_at") or (old["ends_at"] or "" if keep_day else ""),
                            pinned=bool(old["pinned"]), source=source, session=fields.get("session"),
                            messages=fields.get("messages"),
                            # a day given for the change is when it happened; without one it is the day it was told
                            precision=fields.get("precision") or (old["precision"] if keep_day else "day" if _day_or_none(
                                fields.get("valid_from")) else ""),
                            valid_from=ended, section=old["section"], key=old["key"],
                            private=bool(fields.get("private") or old.get("private")))
        if new == target:
            return target
        self.store._exec("UPDATE memories SET valid_until = ?, superseded_by = ?, updated_at = ? WHERE id = ?",
                         (ended, new, store_mod.now_iso(), target))
        if past and source in ("said", "reflect"):
            self.set_follow_up(target, "closed")     # what happened is told: nothing left to ask
            self.store._exec("UPDATE memories SET follow_up = '' WHERE id = ? AND follow_up = 'open'", (new,))
        self._index(target)                      # its span is known now
        self._log("change", target, old["text"], text, source)
        return new

    def _unlink_dropped(self, old: dict, text: str) -> None:
        """When an item is rewritten, the people, places and things its old text named and the new one no longer names
        are no longer what it is about (a link made by relation, never named in the text, stays)."""
        for a in old["about"]:
            names = [a["name"], *(a.get("aliases") or [])]
            if (a["type"] != "self" and len(a["name"] or "") >= 3 and self.holding_text(names, old["text"])
                    and not self.holding_text(names, text)):
                self.store._exec("DELETE FROM memory_entities WHERE memory_id = ? AND entity_id = ?", (old["id"], a["id"]))

    @writes
    def scrub(self, mid: int, text: str, words: list[str] | tuple = ()) -> bool:
        """Rewrites an item that stays but mentioned something forgotten, in place: the new text (which must hold none
        of words), and the log keeps no text of it from before. Its older versions go with what was forgotten."""
        it, text = self.item(mid), " ".join(str(text or "").split())
        if not it or not text or (words and self.holding_text(words, text)):
            return False
        older = [r["id"] for r in self.store._all("SELECT id FROM memories WHERE superseded_by = ? OR merged_into = ?",
                                                  (mid, mid))]
        if older:
            self.forget(older, source="reflect")
        with self.store.transaction():
            self.store._exec("UPDATE memories SET text = ?, updated_at = ? WHERE id = ?", (text, store_mod.now_iso(), mid))
            self.store._exec("UPDATE memory_log SET old_text = NULL, new_text = NULL WHERE memory_id = ?", (mid,))
            self._unlink_dropped(it, text)
            self._index(mid)
            self._log("scrub", mid, None, None, "reflect")
        return True

    @writes
    def supersede(self, old_id: int, new_id: int, relation: str, source: str = "reflect") -> bool:
        """A newer item turned out to be about the same thing as an older one. change: the old one ends the day the new
        one starts. refine or correct: the new one stands in for the old, which no longer comes up (merged)."""
        old, new = self.item(old_id), self.item(new_id)
        if not old or not new or old_id == new_id or old["valid_until"] or old["status"] != "live":
            return False
        now = store_mod.now_iso()
        with self.store.transaction():
            if relation == "change":
                ended = new["valid_from"] or (new["created_at"] or now)[:10]
                self.store._exec("UPDATE memories SET valid_until = ?, superseded_by = ?, key = NULL, updated_at = ? "
                                 "WHERE id = ?", (ended, new_id, now, old_id))
                self._index(old_id)
                if not new["valid_from"]:
                    self.store._exec("UPDATE memories SET valid_from = ? WHERE id = ?", (ended, new_id))
            elif relation in ("refine", "correct"):
                a, b = ({x["id"] for x in i["about"]} - {SELF_ID} for i in (old, new))
                if old["kind"] != new["kind"] or (a and b and not a & b):
                    return False         # a different kind of thing, or about someone else: it cannot stand in for it
                self.store._exec("UPDATE memories SET status = 'merged', merged_into = ?, key = NULL, updated_at = ? "
                                 "WHERE id = ?", (new_id, now, old_id))
                if old["pinned"] or old["importance"] > new["importance"]:
                    imp = max(old["importance"], new["importance"])
                    pinned = old["pinned"] or new["pinned"]
                    self.store._exec("UPDATE memories SET importance = ?, pinned = ?, half_life_days = ? WHERE id = ?",
                                     (imp, pinned, None if pinned else self.half_life(imp), new_id))
            else:
                return False
            self._log(relation, old_id, old["text"], new["text"], source)
        return True

    @writes
    def came_up(self, ids: list[int], source: str = "reflect") -> int:
        """These items were part of a conversation again: used now, one more use, and a longer half-life the longer
        they had gone unused (half_life *= 1 + min(gap / half_life, 1): a recall after a long gap about doubles it, one
        an hour later changes almost nothing). A faded item that comes up is live again."""
        now, n = store_mod.now_iso(), 0
        for it in self.items(sorted({int(i) for i in ids or [] if str(i).isdigit()})):
            hl = it["half_life_days"]
            if hl:
                try:
                    gap = max(0.0, (datetime.fromisoformat(now) - datetime.fromisoformat(it["last_used_at"]))
                              .total_seconds() / 86400)
                except ValueError:
                    gap = 0.0
                hl = min(MAX_HALF_LIFE, hl * (1 + min(gap / hl, 1.0)))
            n += self.store._exec("UPDATE memories SET last_used_at = ?, uses = uses + 1, half_life_days = ?, "
                                  "status = CASE status WHEN 'faded' THEN 'live' ELSE status END WHERE id = ?",
                                  (now, hl, it["id"])).rowcount
        return n

    def follow_ups(self, day: str | None = None, days: int = FOLLOW_UP_DAYS) -> list[dict]:
        """Events still to be asked about that happened in the last `days` days, or since the last conversation when that
        was longer ago, latest first, FOLLOW_UP_MAX of them: one question per conversation, about what happened last."""
        day = day or today()
        # after a long gap, what happened since the last conversation is still news, however long ago it was
        last = self.store._one("SELECT MAX(substr(started_at, 1, 10)) AS d FROM sessions WHERE substr(started_at, 1, 10) "
                               "< ?", (day,))
        since = min(_plus_days(day, -days), (last or {}).get("d") or day)
        rows = self.store._all("SELECT id FROM memories WHERE follow_up = 'open' AND status = 'live' AND valid_until IS "
                               "NULL AND substr(COALESCE(ends_at, happens_at), 1, 10) < ? AND "
                               "substr(COALESCE(ends_at, happens_at), 1, 10) >= ? "
                               "ORDER BY substr(COALESCE(ends_at, happens_at), 1, 10) DESC, importance DESC, id DESC "
                               "LIMIT ?", (day, since, FOLLOW_UP_MAX))
        return self.items([r["id"] for r in rows]) if rows else []

    @writes
    def set_follow_up(self, mid: int, state: str) -> bool:
        """asked: Nova asked about it (never again). closed: the person told how it went."""
        if state not in ("asked", "closed"):
            return False
        # nothing can be asked about how it went before it happened: wishing them well before does not count
        return bool(self.store._exec("UPDATE memories SET follow_up = ? WHERE id = ? AND follow_up = 'open' AND "
                                     "substr(COALESCE(ends_at, happens_at), 1, 10) < ?", (state, mid, today())).rowcount)

    @writes
    def fade(self, day: str | None = None) -> int:
        """Items that went unused until their strength fell under FADE_BELOW stop coming up on their own (faded): events
        of importance 1 or 2, and passing mentions (importance 1) of any kind. What holds until it changes (a fact,
        preference, opinion or way of doing things that matters at all) stays, as it does for a friend who heard it
        once. Nothing is deleted: recall still finds a faded item, and one that comes up again is live again."""
        day, n = day or today(), 0
        holds = ("kind != 'event' AND importance >= 2 AND valid_until IS NULL AND superseded_by IS NULL AND "
                 "merged_into IS NULL")
        self.store._exec(f"UPDATE memories SET status = 'live' WHERE status = 'faded' AND {holds}")
        for it in self.items([r["id"] for r in self.store._all(
                "SELECT id FROM memories WHERE status = 'live' AND importance <= 2 AND pinned = 0 AND "
                f"half_life_days IS NOT NULL AND NOT ({holds})")]):
            if self.strength(it, day) < FADE_BELOW:
                self.store._exec("UPDATE memories SET status = 'faded', updated_at = ? WHERE id = ?",
                                 (store_mod.now_iso(), it["id"]))
                self._log("fade", it["id"], None, None, "daily")
                n += 1
        return n

    @writes
    def keep_period(self, scale: str, start: str, end: str, text: str, ids: list[int]) -> bool:
        """What was going on in a week, month or year that has ended, with the ids of the items it was drawn from.
        Kept on the time line, beside the items: it tells the past and is never shown as something true now."""
        text = " ".join(strip_date_mark(text or "").split())
        if not text or len(text) > MAX_ENTRY_CHARS or scan_text(text):
            return False
        return bool(self.store._exec(
            "INSERT OR IGNORE INTO periods(scale, start, end, text, covers, created_at, origin) VALUES (?,?,?,?,?,?,?)",
            (scale, start, end, text, json.dumps(sorted(set(ids))), store_mod.now_iso(), self._origin())).rowcount)

    def periods(self, lo: str = "", hi: str = "") -> list[dict]:
        """The time line's periods that overlap lo to hi, in time order, a year before its months."""
        return [dict(r, covers=json.loads(r["covers"] or "[]")) for r in self.store._all(
            "SELECT * FROM periods WHERE start <= ? AND end >= ? AND text != ? ORDER BY start, end DESC",
            (hi or "9999-12-31", lo or "0000-01-01", words_mod.WIPED))]

    @writes
    def pin(self, mid: int, on: bool = True, source: str = "window") -> bool:
        """A pinned item never fades and always counts as important to keep; unpinned, it fades by its importance."""
        it = self.item(mid)
        if not it:
            return False
        self.store._exec("UPDATE memories SET pinned = ?, half_life_days = ?, updated_at = ? WHERE id = ?",
                         (1 if on else 0, None if on else self.half_life(it["importance"]), store_mod.now_iso(), mid))
        self._log("pin" if on else "unpin", mid, None, None, source)
        return True

    @writes
    def merge(self, ids: list[int], into: int, source: str = "consolidate") -> int:
        """These items are covered by `into` (a gist or a fuller copy): they stay readable through it but no longer come
        up on their own. Their uses add up on `into`, and the longest half-life and highest importance win."""
        keep = self.item(into)
        if not keep or keep["status"] != "live":
            return 0
        n, now = 0, store_mod.now_iso()
        with self.store.transaction():
            for it in self.items([i for i in ids if i != into]):
                if it["status"] != "live" or it["valid_until"] or it["pinned"] or it["key"]:
                    continue
                self.store._exec("UPDATE memories SET status = 'merged', merged_into = ?, updated_at = ? WHERE id = ?",
                                 (into, now, it["id"]))
                keep = self.item(into)
                hl = None if keep["half_life_days"] is None or it["half_life_days"] is None else max(
                    keep["half_life_days"], it["half_life_days"])
                self.store._exec("UPDATE memories SET uses = uses + ?, half_life_days = ?, importance = ?, "
                                 "last_used_at = max(last_used_at, ?) WHERE id = ?",
                                 (it["uses"], hl, max(keep["importance"], it["importance"]), it["last_used_at"], into))
                self._log("merge", it["id"], None, None, source)
                n += 1
        return n

    @writes
    def consolidated(self, eid: int, summary: str | None = None) -> None:
        """The daily pass looked at this entity now, and maybe gave it a fresh one-line summary."""
        now = store_mod.now_iso()
        if summary is not None and eid != SELF_ID:
            self.store._exec("UPDATE entities SET summary = ?, updated_at = ? WHERE id = ?",
                             (" ".join(summary.split())[:160], now, eid))
        self.store._exec("UPDATE entities SET consolidated_at = ? WHERE id = ?", (now, eid))
