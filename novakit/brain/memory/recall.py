"""Recall: scoring and the pack for one request, the active block at the start of a conversation, past talk."""

from __future__ import annotations

import re

from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.brain.memory.words import stems as _stems
from novakit.brain.memory.items import COMING_DAYS, ItemsMixin, PACK_CHARS, PACK_CUT, PACK_ITEMS, SELF_ID
from novakit.brain.memory.render import (_clip, _day_or_none, _plus_days, _row, _shortest, in_order, next_yearly,
                                         render_item, today)

from typing import TYPE_CHECKING
from novakit.brain.memory.recall_history import LOOSE_CUT, NOTHING_MORE, day_of, rare_words, lately_block

if TYPE_CHECKING:
    from novakit.brain.memory.memory import Memory


ACTIVE_TOKENS = 1500        # default budget of the active block (setting memory.active_tokens)

SHARES = {"about": 600, "people": 300, "coming": 150, "ask": 80, "lately": 220, "else": 150}   # its parts, in tokens

PACK_COVER = 0.4    # a request word left out by the best matches brings its own best item if it scores this share

FADED_MARGIN = 0.7          # a faded item joins when it is the best text match and nothing current comes this close


def _soon(i: dict, day: str) -> str:
    """The day an item falls next (a yearly one this year or next), "" when not within the coming days."""
    if not i["happens_at"]:
        return ""
    start = next_yearly(i["happens_at"], day) if i.get("precision") == "yearly" else i["happens_at"][:10]
    end = start if i.get("precision") == "yearly" else (i["ends_at"] or i["happens_at"])[:10]
    return start if day <= end and start <= _plus_days(day, COMING_DAYS) else ""


def recall_context(memory: Memory, store, text: str, look: list[str] | tuple = (), past: bool = False,
                   skip: int | None = None, first: bool = False) -> str:
    """The recall pack for one request (no model call): what is known that bears on these words, and when nothing
    known matches (or the local model says they refer to something from before) the best lines from past conversations.
    On the first request of a conversation (first) also what a friend would ask about or wish them well for now. ""
    when nothing bears on them. skip: the conversation going on now."""
    try:
        # what bears on the request comes with it even when the active block shows it too: in a long life the block
        # is large, and the few lines that matter are named again where the model is looking
        items, matched = memory.pack(text, look)
        lines = []
        day = today()
        if first:
            ask = memory.follow_ups(day)[:1]
            soon = [i for i in memory.current() if i["kind"] == "event" and i["happens_at"]
                    and day <= i["happens_at"][:10] <= _plus_days(day, 1)][:1]
            for i in ask:
                lines.append(user_profile.fill("[If {user} came to talk: ask how this went] ") + render_item(i, day))
            for i in soon:
                lines.append(user_profile.fill("[If {user} came to talk: wish them well for this] ") + render_item(i, day))
        if items:
            lines.append(memory.render_recalled(items))
        rare = list(look) or rare_words(store, ItemsMixin._words(text))
        held = set(_stems(" ".join(i["text"] for i in matched))) if matched else set()
        # it touches what they asked to forget, and nothing known holds the other telling words of the request:
        # never "you never told me" (a question about someone still known is answered from what is known)
        gone = memory.forgotten_words(text)
        if gone and not any(set(_stems(w)) & held for w in rare if w not in gone):
            lines.append(user_profile.fill(LET_GO))
        if order := in_order(matched, day):
            lines.append(order)
        # what was told but never kept as an item (a dream, a joke) is still in the talk: rare words of the request
        # that nothing known holds are looked for there too
        loose = [w for w in rare_words(store, rare, LOOSE_CUT) if not set(_stems(w)) & held] if matched else []
        if past or not (matched or lines) or loose:
            broad = past or not (matched or lines)
            words = rare if broad else loose
            query = " OR ".join(f'"{w}"' for w in words)
            hits = store.search(query, limit=8, skip=skip) if words else []
            # a line that shares one word with a request of several is chance, not the talk that is meant (a word said
            # in only a line or two is not); and only what the person said, never Nova's own replies
            need = min(2, len(words)) if broad else 1
            few = set(_stems(" ".join(rare_words(store, words, LOOSE_CUT)))) if broad and need > 1 else set()

            def meant(h: dict) -> bool:
                said = {m.lower() for m in re.findall(r"\[([^\[\]]*)\]", h.get("snippet") or "")}
                return len(said) >= need or bool(few & set(_stems(" ".join(said))))
            hits = [h for h in hits if h.get("role") == "user" and meant(h)][:2]
            for h in hits:
                said = re.sub(r"\[([^\[\]]*)\]", r"\1", h["snippet"])        # without the match marks
                lines.append(f"- {day_of(h['ts'])}, " + user_profile.fill("{User} said: ") + _clip(said, 240))
        if not lines:
            return NOTHING_MORE
        return ("[Things you know that may bear on this. The dates, lengths and gaps here are worked out already: "
                "say them as given. Add nothing they do not say (a reason, a relation, a feeling). Answer from what "
                "holds now, say it as a friend would, not as a list, and leave the rest.]\n" + "\n".join(lines))
    except Exception as e:                       # it never stands in the way of the request
        log(f"  (no recall pack: {type(e).__name__})")
        return ""


# said only after a search found nothing (the recall tool), never in the pack, where it would stop the search
MAYBE_LET_GO = ("[{User} once asked you to let some things go. What was not found may be one of them: say you have "
                "nothing on that now, never that they did not tell you.]")

LET_GO = ("[Something {user} asked you to forget had to do with this. Do not guess at it and do not say they never "
          "told you: tell them in a few words, speaking to them, that they asked you to let that go.]")


class RecallMixin:
    """The part of Memory that recalls and builds the active block."""

    def _scored(self, text: str, look: list[str] | tuple = (), include_past: bool = False,
                limit: int = 40) -> list[tuple[float, dict]]:
        """(score, item) for items that match text by a name they are about or by their words, best first.
        score = relevance (best text match 1, a named entity adds 0.3) + 0.5 strength + 0.5 importance / 5. Ended and
        faded items only with include_past, but a faded one about a person or thing named comes along anyway."""
        day = today()
        words = self._words(" ".join([text, *look]))
        words = [w for w in words if w not in self._common(words)]
        named = self.entity_hits(" ".join([text, *look]))
        # someone named by how they are related ("my sister") is searched by their name too, and an item that names
        # them in its text counts as about them, so what was said under another person ("Sam is Maya's partner") comes
        own = self._name_cache()["own"] if named else {}
        names = [own[eid] for eid in named if own.get(eid)]
        words += [w for n in names for w in self._words(n) if w not in words]
        rel: dict[int, float] = {}
        about: set[int] = set()
        hits = self.text_hits(text, limit, words=words) if words else []
        best = min((s for _, s in hits), default=0.0)
        for mid, s in hits:
            rel[mid] = (s / best) if best else 0.0
        text_rel = dict(rel)
        if named:
            marks = ",".join("?" for _ in named)
            linked = {r["memory_id"] for r in self.store._all(
                f"SELECT DISTINCT memory_id FROM memory_entities WHERE entity_id IN ({marks})", named)}
            about = set(linked)
            q = " OR ".join('text : "{}"'.format(n.replace('"', "")) for n in names)
            try:
                linked |= {r["id"] for r in self.store._all(
                    "SELECT rowid AS id FROM memories_fts WHERE memories_fts MATCH ? LIMIT ?", (q, limit))} if q else set()
            except Exception:
                pass
            for mid in linked:
                rel[mid] = rel.get(mid, 0.0) + 0.3
        if not rel:
            return []
        if not include_past:
            # words that fit how it used to be find what holds now (which shows how it was under it)
            step, hop = dict(rel), 0
            while step and hop < 4:
                rows = self.store._all(f"SELECT id, superseded_by FROM memories WHERE superseded_by IS NOT NULL AND id IN "
                                       f"({','.join('?' * len(step))})", list(step))
                step, hop = {}, hop + 1
                for r in rows:
                    nxt, got = r["superseded_by"], rel.get(r["id"], 0.0)
                    if got > rel.get(nxt, 0.0):
                        rel[nxt] = step[nxt] = got
        out = []
        got = self.items(list(rel))
        # what has faded comes back when the person or thing it is about is named, as with a friend, or when it is the
        # best match of the words by a clear margin over anything that holds now
        live_best = max((text_rel.get(i["id"], 0.0) for i in got if i["status"] == "live" and not i["valid_until"]),
                        default=0.0)
        asked = set(words)
        for it in got:
            # or when two different words of the request are in its own text
            clear = (text_rel.get(it["id"], 0.0) >= 0.99 and live_best <= FADED_MARGIN) or (
                it["status"] == "faded" and len(asked & set(self._words(it["text"]))) >= 2)
            now = not it["valid_until"] and (it["status"] == "live" or (it["status"] == "faded" and
                                                                        (it["id"] in about or clear)))
            if it["status"] == "merged" or not (include_past or now):
                continue
            out.append((rel[it["id"]] + 0.5 * self.strength(it, day) + 0.5 * it["importance"] / 5, it))
        out.sort(key=lambda p: (-p[0], -p[1]["id"]))
        return out

    def pack(self, text: str, look: list[str] | tuple = (), skip: set[int] | None = None) -> tuple[list, list]:
        """The per-turn recall pack (no model): (items to show, every item that matched). Items that bear on what was
        just said, scoring at least 0.6 of the best, at most 6 and about 300 tokens, leaving out what the active block
        already shows (skip) and what has faded or ended. The matches include the skipped ones, so a line about their
        order can name them."""
        scored = self._scored(text, look)
        if not scored:
            return [], []
        top = scored[0][0]
        out, matched, used = [], [], 0
        for s, it in scored:
            if s < PACK_CUT * top or len(matched) >= PACK_ITEMS:
                break
            matched.append(it)
            if skip and it["id"] in skip:
                continue
            size = len(it["text"]) + 40
            if used + size > PACK_CHARS:
                continue
            out.append(it)
            used += size
        self._cover(text, look, scored, out, matched, used, skip or set())
        return out, matched

    def _cover(self, text: str, look, scored: list, out: list, matched: list, used: int, skip: set[int]) -> None:
        """Each person or thing the request names, and each of its words that finds something, brings its best item
        when the best matches overall left it out: a dinner for three brings what holds for every guest, and "where
        did I work when we got the dog" brings the work as well as the dog. A word needs a match close enough to the
        best; a name does not."""
        top, shown = scored[0][0], {it["id"] for it in out} | set(skip)
        named = self.entity_hits(" ".join([text, *look]))
        # one named brings up to three of its own (what they are up to, not only their best-known line); several
        # named share that room
        each = max(1, 3 // len(named)) if named else 1
        groups = [({it["id"] for _, it in scored if any(a["id"] == eid for a in it["about"])}, 0.0, each)
                  for eid in named for _ in range(each)]
        # only telling words: not common in memory, and not said in many lines of talk ("days", "these" never count)
        words = rare_words(self.store, [w for w in self._words(text) if w not in self._common(self._words(text))])
        groups += [({mid for mid, _ in self.text_hits(w, 8, words=[w])}, PACK_COVER * top, 1) for w in words[:8]]
        for ids, floor, want in groups:
            if not ids or len(out) >= PACK_ITEMS + 3 or len(ids & shown) >= want:
                continue
            ids = ids - shown
            best = next((it for s, it in scored if it["id"] in ids and s >= floor), None)
            if best is None or used + len(best["text"]) + 40 > PACK_CHARS + 400:
                continue
            out.append(best)
            shown.add(best["id"])
            used += len(best["text"]) + 40
            if best not in matched:
                matched.append(best)

    def recall_items(self, text: str, look: list[str] | tuple = (), skip: set[int] | None = None) -> list[dict]:
        return self.pack(text, look, skip)[0]

    def _before_map(self) -> dict[int, list[int]]:
        """Which items each item ended when things changed: {newer id: [older ids]}, one read per memory version."""
        if getattr(self, "_before_at", None) != self._version:
            self._before = {}
            for r in self.store._all("SELECT id, superseded_by FROM memories WHERE superseded_by IS NOT NULL "
                                     "AND status != 'forgotten' ORDER BY id DESC"):
                self._before.setdefault(r["superseded_by"], []).append(r["id"])
            # those that ended alongside a change (the manager at a job that ended), not earlier versions of it
            self._alongside = {r["memory_id"] for r in self.store._all(
                "SELECT memory_id FROM memory_log WHERE action = 'change' AND source = 'update'")}
            self._before_at = self._version
        return self._before

    def earlier(self, it: dict, n: int = 3) -> list[dict]:
        """What this item ended when things changed (the older version, and what no longer held with it), and what
        those had ended in turn, newest first, at most n."""
        before, out, todo = self._before_map(), [], [it["id"]]
        while todo and len(out) < n:
            for i in before.get(todo.pop(0), []):
                if i not in out and len(out) < n:
                    out.append(i)
                    todo.append(i)
        got = {i["id"]: i for i in self.items(out)} if out else {}
        return [got[i] for i in out if i in got]

    def show(self, it: dict, day: str, versions: int = 2) -> str:
        """An item as render_item shows it, with up to `versions` of what it replaced as its timeline."""
        if not versions or it.get("valid_until"):
            return render_item(it, day)
        before = self.earlier(it, versions + 2)
        olds = [b for b in before if b["id"] not in self._alongside][:versions]
        out = render_item(it, day, olds)
        for b in before:
            if b["id"] in self._alongside:
                out += "\n    Ended with it: " + render_item(b, day).removeprefix("No longer true, ")
        return out

    def search_items(self, queries: list[str], about: str = "", from_date: str = "", to_date: str = "",
                     include_past: bool = False, limit: int = 12) -> list[dict]:
        """The recall tool's items: for each query the best matches, the items about an entity named in about, and
        events (or items learned) between the dates; with include_past also ended and faded ones. Best first, or in
        time order when dates are given."""
        got: dict[int, tuple[float, dict]] = {}
        for q in [q for q in queries or [] if (q or "").strip()][:5]:
            for s, it in self._scored(q, include_past=include_past)[:limit]:
                if s > got.get(it["id"], (0, None))[0]:
                    got[it["id"]] = (s, it)
        if (about or "").strip():
            for eid in self.entity_hits(about) or []:
                ids = [r["memory_id"] for r in self.store._all(
                    "SELECT memory_id FROM memory_entities WHERE entity_id = ?", (eid,))]
                for it in self.items(ids):
                    if it["status"] == "merged" or (not include_past and (it["status"] != "live" or it["valid_until"])):
                        continue
                    got.setdefault(it["id"], (0.3 + 0.5 * self.strength(it) + 0.5 * it["importance"] / 5, it))
        lo, hi = _day_or_none(from_date), _day_or_none(to_date)
        if lo or hi:
            lo, hi = lo or "0000-01-01", hi or "9999-12-31"
            rows = self.store._all("SELECT id FROM memories WHERE status != 'merged' AND ((happens_at IS NOT NULL AND "
                                   "substr(happens_at, 1, 10) <= ? AND substr(COALESCE(ends_at, happens_at), 1, 10) >= ?) "
                                   "OR (happens_at IS NULL AND substr(created_at, 1, 10) BETWEEN ? AND ?))",
                                   (hi, lo, lo, hi))
            dated = {r["id"] for r in rows}
            if got:
                got = {k: v for k, v in got.items() if k in dated} or got
            if not queries or not got:
                for it in self.items(sorted(dated)[-60:]):
                    if include_past or (it["status"] == "live" and not it["valid_until"]):
                        got.setdefault(it["id"], (0.5, it))
            ranked = sorted(got.values(), key=lambda p: ((p[1]["happens_at"] or p[1]["created_at"]), p[1]["id"]))
            return [it for _, it in ranked][-limit:]
        return [it for _, it in sorted(got.values(), key=lambda p: (-p[0], -p[1]["id"]))][:limit]

    def render_recalled(self, items: list[dict]) -> str:
        """Items as the model sees them when they come back: id, kind, the date with how long ago, and who or what
        they are about; an ended or faded one says so."""
        day, lines = today(), []
        ids = {i["id"] for i in items}
        # two people with one name in what came back: said once, plainly, so they are never taken for one
        by_name: dict[str, dict[int, str]] = {}
        for it in items:
            for a in it["about"]:
                if a["type"] != "self":
                    by_name.setdefault(a["name"].casefold(), {})[a["id"]] = a["name"] + (
                        f" ({a['relation']})" if a.get("relation") else "")
        for same in (v for v in by_name.values() if len(v) > 1):
            lines.append(f"- {len(same)} different people share a name here: " + "; ".join(same.values())
                         + ". Keep them apart.")
        for it in items:
            if it.get("valid_until") and it.get("superseded_by") in ids:
                continue                             # it is in the timeline of what replaced it
            names = [a["name"] + (f" ({a['relation']})" if a.get("relation") else "") for a in it["about"]
                     if a["type"] != "self"]
            mark = ("; faded, long ago" if it["status"] == "faded" else "") + (
                user_profile.fill("; between you and {user} only") if it.get("private") else "")
            lines.append(f"- [{it['id']}, {it['kind']}{mark}] {self.show(it, day, 3)}"
                         + (f" (about {', '.join(names)})" if names else ""))
            if it["source"] == "consolidate":        # what a lasting item was drawn from stays readable through it
                lines += [f"    from: {render_item(c, day)}" for c in self.items([r["id"] for r in self.store._all(
                    "SELECT id FROM memories WHERE merged_into = ? ORDER BY id LIMIT 8", (it["id"],))])]
        return "\n".join(lines)

    # ---- the active block ----------------------------------------------------------------------------------------
    def active_block(self, skip: int | None = None, tokens: int | None = None) -> str:
        """What Nova has in mind about the person at the start of a conversation, within a budget (setting
        memory.active_tokens, given as tokens): about them, the people and places closest to them, what is coming up, the last few
        conversations, and the names of everything else it knows. While everything fits, everything is in it. The same
        memory on the same day gives the same text, so the prompt cache holds. skip: the conversation going on now."""
        day = today()
        budget = int(tokens or ACTIVE_TOKENS) * 4      # about four characters a token
        share = {k: budget * v // sum(SHARES.values()) for k, v in SHARES.items()}
        everything = self.current()
        strong = {i["id"]: self.strength(i, day) for i in everything}      # worked out once per item
        ranks = {i["id"]: i["importance"] / 5 + strong[i["id"]] + (10 if i["pinned"] else 0) for i in everything}
        hidden = [i for i in everything if i.get("private")]
        items = [i for i in everything if not i.get("private")]
        by_entity: dict[int, list[dict]] = {}
        for i in items:
            for a in i["about"]:
                if a["id"] != SELF_ID:
                    by_entity.setdefault(a["id"], []).append(i)
        coming = sorted((i for i in items if _soon(i, day) and (i["kind"] == "event" or i.get("precision") == "yearly")),
                        key=lambda i: (_soon(i, day), i["id"]))
        asks = [i for i in self.follow_ups(day) if i["id"] not in {c["id"] for c in coming}]
        shown: set[int] = {i["id"] for i in coming + asks}
        about_self = [i for i in items if i["id"] not in shown and not any(a["id"] != SELF_ID for a in i["about"])]
        ents = {e["id"]: e for e in self.entities()}
        people = sorted(by_entity, key=lambda e: (-sum(strong[i["id"]] * i["importance"] for i in by_entity[e]), e))
        carry = 0
        out = []
        # about them: pinned first, then the strongest, shown in the order they were learned
        room = share["about"] + carry
        lines, used = self._fill(sorted(about_self, key=lambda i: -ranks[i["id"]]), room, day)
        carry = room - used
        if lines:
            out.append(user_profile.fill("About {user}\n") + "\n".join(lines))
        # what was told in confidence: never for anyone else's ears
        lines, used = self._fill(sorted(hidden, key=lambda i: -ranks[i["id"]]), carry, day)
        carry -= used
        if lines:
            out.append(user_profile.fill("Between you and {user} only\n") + "\n".join(lines))
            shown |= {i["id"] for i in hidden if any(i["text"] in x for x in lines)}
        # the people and places closest to them, each with what is known about them: first the best item of each (or
        # its summary), then more of their items, strongest first, while there is room
        rows, room = self._close_people(people, ents, by_entity, ranks, shown, share["people"] + carry, day)
        named = set(rows)
        carry = room
        if rows:
            out.append("Close people and places\n" + "\n".join(_row(r["head"], [x for _, x in sorted(r["parts"])])
                                                             for r in rows.values()))
        room = share["coming"] + carry
        lines, used = self._fill(coming, room, day, keep_order=True)
        carry = room - used
        if lines:
            out.append("Coming up\n" + "\n".join(lines))
        room = share["ask"] + carry
        lines, used = self._fill(asks, room, day, keep_order=True)
        carry = room - used
        if lines:
            out.append("To ask about\n" + "\n".join(lines))
        room = share["lately"] + carry
        lately = lately_block(self.store, skip, n=3, limit=room)
        carry = room - len(lately)
        if lately:
            out.append(lately)
        rest = [ents[e]["name"] for e in people if e not in named and e in ents]
        if rest:
            room = share["else"] + carry
            names = []
            for n in rest:
                if sum(len(x) + 2 for x in names) + len(n) > room:
                    break
                names.append(n)
            if names:
                out.append("What else you know about: " + ", ".join(names))
        self.active_ids = shown | {i["id"] for i in about_self if any(i["text"] in x for x in out)}
        if not out:
            return user_profile.fill("## What you know about {user}\n(Nothing yet.)")
        whole = all(i["id"] in self.active_ids for i in everything)
        lead = ("This is everything you know about {user}." if whole else
                "This is the most important part of what you know about {user}. More comes with a request.")
        return user_profile.fill("## What you know about {user}\n" + lead + "\n") + "\n".join(out)

    def _close_people(self, people: list, ents: dict, by_entity: dict, ranks: dict, shown: set, room: int,
                      day: str) -> tuple[dict, int]:
        """The rows for the people and places closest to them: first the best item of each (or its summary), then
        more of their items, strongest first, while there is room. Adds what it shows to shown."""
        rows: dict = {}
        for eid in people:
            e = ents.get(eid)
            if not e:
                continue
            mine = sorted((i for i in by_entity[eid] if i["id"] not in shown), key=lambda i: -ranks[i["id"]])
            head = "- " + e["name"] + (f", {e['relation']}" if e["relation"] else "")
            first = [e["summary"]] if e["summary"] else [self.show(i, day) for i in mine[:1]]
            head += ":" if first or len(mine) > 1 else ""
            cost = len(head) + sum(len(x) + 1 for x in first) + 1
            if cost > room:
                continue
            room -= cost
            rows[eid] = {"head": head, "parts": [(0, x) for x in first], "more": mine[0 if e["summary"] else 1:]}
            shown |= {i["id"] for i in mine[:0 if e["summary"] else 1]}
        extra = sorted(((i, eid) for eid, r in rows.items() for i in r["more"]), key=lambda p: -ranks[p[0]["id"]])
        for i, eid in extra:
            if i["id"] in shown or _shortest(i) + 1 > room:
                continue
            text = self.show(i, day)
            if len(text) + 1 > room:
                continue
            room -= len(text) + 1
            rows[eid]["parts"].append((i["id"], text))
            shown.add(i["id"])
        return rows, room

    def _fill(self, ranked: list[dict], room: int, day: str, keep_order: bool = False) -> tuple[list[str], int]:
        """Lines for the best-ranked items that fit in room characters, in the order they were learned (or as given)."""
        chosen, used = [], 0
        for i in ranked:
            if used + _shortest(i) + 3 > room:      # it cannot fit: no need to write it out
                continue
            line = "- " + self.show(i, day)
            if used + len(line) + 1 > room:
                continue
            chosen.append((i, line))
            used += len(line) + 1
        if not keep_order:
            chosen.sort(key=lambda p: p[0]["id"])
        return [line for _, line in chosen], used

    def prompt_block(self) -> str:
        return self.active_block()
