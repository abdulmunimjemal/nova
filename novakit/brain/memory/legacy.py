"""The old section API (entries, add, replace, remove) as a view over items, and moving an older Nova's files in."""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from novakit.core import user as user_profile
from novakit.core import store as store_mod
from novakit.core.log import log
from novakit.brain.memory.threats import threat_reason
from novakit.brain.memory.items import (DEFAULT_HALF_LIFE, MAX_ENTRY_CHARS, SECTIONS, _norm, closest_entries,
                                        find_entry, scan_text)
from novakit.brain.memory.render import _STORED_DATE, _numbered, strip_date_mark, today
from novakit.brain.memory.writer import writes


ENTRY_DELIMITER = "\n§\n"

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

MIGRATED_KEY = "memory.migrated"                              # state: the section files were moved in

_KEPT_LINE = re.compile(r"^[^:\n]{1,60}, last run:")          # a line keep_line owns (integrations/delegate_memory)

def _render_entry(entry: str) -> str:
    """One memory entry as it goes into the system prompt. The write-time scan misses hand edits
    and files synced from elsewhere, so every entry is scanned again here (Hermes's load-time
    rescan): a poisoned entry stays on disk for review but its text never reaches the model."""
    if why := threat_reason(entry):
        return f"- [BLOCKED: this entry {why}, so it is hidden. It stays saved for the user to review.]"
    return "- " + entry.replace("\n", "\n  ")


class LegacyMixin:
    """The part of Memory that keeps the old section API and the file move."""

    # ---- the section view (for callers that think in sections) ---------------------------------------------
    @staticmethod
    def section_of(it: dict) -> str:
        if it.get("section") in SECTIONS:
            return it["section"]
        types = {a["type"] for a in it.get("about") or []}
        if it["kind"] == "procedure":
            return "tools" if types - {"self"} else "nova"
        if "person" in types:
            return "people"
        if "project" in types:
            return "projects"
        return "user"

    def _section_items(self, section: str) -> list[dict]:
        return [i for i in self.current() if self.section_of(i) == section]

    def dated(self, section: str) -> list[tuple[str, str]]:
        """(day it became known, text) of every current item in the section."""
        return [((i["valid_from"] or i["created_at"] or "")[:10], i["text"]) for i in self._section_items(section)]

    def entries(self, section: str) -> list[str]:
        return [t for _, t in self.dated(section)]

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

    @writes
    def add(self, section: str, entry: str, source: str = "nova") -> str:
        if err := self._check_section(section):
            return err
        entry = strip_date_mark(entry)
        if not entry:
            return "Nothing saved: the entry is empty."
        if len(entry) > MAX_ENTRY_CHARS:
            return (f"Nothing saved: the entry is {len(entry)} chars; keep one entry under "
                    f"{MAX_ENTRY_CHARS} chars (one short fact). Procedures belong in a skill.")
        if why := scan_text(entry):
            return why
        with self._lock:
            entries = self.entries(section)
            if entry in entries or _norm(entry) in {_norm(e) for e in entries}:
                return f"Already remembered (no duplicate added). {self._usage(section, entries)}."
            new = entries + [entry]
            limit = self.limits[section]
            if self._size(new) > limit:
                over = self._size(new) - limit
                return (f"Section '{section}' is full: {self._usage(section, entries)}; this entry "
                        f"({len(entry)} chars) would go over by {over:,} chars. Nothing was saved. "
                        f"Make room first: merge related entries, shorten long ones, or remove stale ones, "
                        f"then add again.\n"
                        f"Current entries:\n{_numbered(entries)}")
            try:
                self.remember(entry, kind="procedure" if section in ("tools", "nova") else "fact", section=section,
                              source=source, importance=3)
            except ValueError as e:
                return str(e)
            return f"Saved to {section}. {self._usage(section, new)}."

    def _find(self, section: str, old_substring: str, verb: str) -> tuple[dict | None, str]:
        items = self._section_items(section)
        entries = [i["text"] for i in items]
        idx, cands = find_entry(entries, old_substring)
        if idx is None:
            return None, self._no_match(section, entries, old_substring, cands, verb)
        return items[idx], ""

    @writes
    def replace(self, section: str, old_substring: str, new_entry: str, source: str = "nova") -> str:
        """Replaces the WHOLE entry that contains old_substring with new_entry."""
        if err := self._check_section(section):
            return err
        old_substring, new_entry = strip_date_mark(old_substring), strip_date_mark(new_entry)
        if not old_substring:
            return "Nothing changed: old_text is empty. Give a short unique part of the entry to replace."
        if not new_entry:
            return "Nothing changed: the new entry is empty. Use remove to delete an entry."
        if len(new_entry) > MAX_ENTRY_CHARS:
            return f"Nothing changed: the new entry is {len(new_entry)} chars; keep it under {MAX_ENTRY_CHARS}."
        if why := scan_text(new_entry):
            return why
        with self._lock:
            it, why = self._find(section, old_substring, "replace")
            if it is None:
                return why
            entries = self.entries(section)
            new = [new_entry if e == it["text"] else e for e in entries]
            if self._size(new) > self.limits[section]:
                return (f"Nothing changed: the replacement would put {section} over its limit "
                        f"({self._size(new):,}/{self.limits[section]:,} chars). Shorten it, or remove "
                        f"stale entries first.\nCurrent entries:\n{_numbered(entries)}")
            same = self._same_as(new_entry)
            if same and same != it["id"]:            # replacing with an existing entry merges them
                self.forget([it["id"]], source)
            elif new_entry != it["text"]:
                self.relate(it["id"], "refine", new_entry, source, valid_from=today())
            return f"Updated in {section}. Old entry was: \"{it['text']}\". {self._usage(section)}."

    @writes
    def keep_line(self, section: str, start: str, entry: str, source: str = "nova") -> str:
        """The one entry that begins with `start` says `entry` from now on; an empty entry takes it away. For what Nova
        itself keeps up to date (how the last run of a tool went)."""
        if err := self._check_section(section):
            return err
        old = self.store._one("SELECT id, text FROM memories WHERE key = ?", (start,)) or next(
            (i for i in self._section_items(section) if i["text"].startswith(start)), None)
        if (old and old["text"] == entry) or (not old and not entry):
            return "Nothing to change."
        if not entry:
            self.forget([old["id"]], source)
            return f"Removed from {section}: \"{old['text']}\"."
        if old:
            self.relate(old["id"], "refine", entry, source)
            self.store._exec("UPDATE memories SET key = ? WHERE id = ?", (start, old["id"]))
            return f"Updated in {section}."
        try:
            self.remember(entry, kind="procedure", section=section, source=source, importance=3, key=start)
        except ValueError as e:
            return str(e)
        return f"Saved to {section}."

    @writes
    def remove(self, section: str, old_substring: str, source: str = "nova") -> str:
        if err := self._check_section(section):
            return err
        old_substring = strip_date_mark(old_substring)
        if not old_substring:
            return "Nothing removed: old_text is empty. Give a short unique part of the entry to remove."
        with self._lock:
            it, why = self._find(section, old_substring, "remove")
            if it is None:
                return why
            self.forget([it["id"]], source)
            return f"Removed from {section}: \"{it['text']}\". {self._usage(section)}."

    def _no_match(self, section: str, entries: list[str], old: str, cands: list[int], verb: str) -> str:
        if cands:
            return (f"Nothing changed: '{old}' matches {len(cands)} different entries in {section}. "
                    f"Use more of the text so it matches one:\n" + _numbered([entries[i] for i in cands]))
        close = closest_entries(entries, old)
        hint = ("Closest entries:\n" + _numbered(close)) if close else ("Entries:\n" + _numbered(entries))
        return (f"Nothing changed: no entry in {section} contains '{old}'. Retry the {verb} with text "
                f"copied from the entry.\n{hint}")

    def as_dict(self) -> dict:
        out = {}
        for s in SECTIONS:
            dated = self.dated(s)
            entries = [t for _, t in dated]
            out[s] = {"title": section_title(s), "entries": entries, "days": [d for d, _ in dated],
                      "chars": self._size(entries), "limit": self.limits[s],
                      "blocked": [i for i, e in enumerate(entries) if threat_reason(e)]}
        return out

    def history(self, limit: int = 50) -> list[dict]:
        """The newest changes first: ts, action, memory_id, old, new, source."""
        return [{"ts": r["ts"], "action": r["action"], "memory_id": r["memory_id"], "old": r["old_text"],
                 "new": r["new_text"], "source": r["source"]}
                for r in self.store._all("SELECT * FROM memory_log ORDER BY id DESC LIMIT ?", (limit,))]

    # ---- moving an older Nova's files in -------------------------------------------------------------------
    def _migrate_files(self) -> dict | None:
        """Once: the section files (and history.jsonl) become items, one per entry, text verbatim, and log rows. First a
        copy of every file goes to memory/legacy-<day>/; the files themselves are never changed or deleted, so nothing
        is lost and an older Nova still reads them. Returns what was moved, or None when there was nothing to do."""
        if self.store.get_state(MIGRATED_KEY):
            return None
        files = {s: self.dir / f"{s}.md" for s in SECTIONS if (self.dir / f"{s}.md").is_file()}
        hist = self.dir / "history.jsonl"
        if not files and not hist.is_file():
            with self.store.transaction():
                if not self.store.get_state(MIGRATED_KEY):
                    self.store.set_state(MIGRATED_KEY, {"at": store_mod.now_iso(), "entries": 0, "items": 0})
            return None
        legacy = self._legacy_copy([*files.values(), hist])
        log_rows = []
        if hist.is_file():
            for line in hist.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    log_rows.append(row)
        added: dict[str, str] = {}
        for r in log_rows:                       # when each text was first written
            if r.get("action") in ("add", "replace") and r.get("new"):
                added.setdefault(strip_date_mark(str(r["new"])), str(r.get("ts") or ""))
        now = store_mod.now_iso()
        with self.store.transaction():
            if self.store.get_state(MIGRATED_KEY):           # another process moved them in meanwhile
                return None
            n_entries, ids = 0, []
            for s, f in files.items():
                mtime = datetime.fromtimestamp(f.stat().st_mtime).astimezone().isoformat(timespec="seconds")
                raw = f.read_text(encoding="utf-8-sig", errors="replace")
                for e in (x.strip() for x in raw.split(ENTRY_DELIMITER)):
                    if not e:
                        continue
                    n_entries += 1
                    m = _STORED_DATE.match(e)
                    day, text = (m.group(1), e[m.end():].strip()) if m else ("", e)
                    first = added.get(text, "")
                    created = (first if first and (not day or first.startswith(day))
                               else f"{day}T12:00:00" if day else first or mtime)
                    kept = _KEPT_LINE.match(text)
                    taken = kept and self.store._one("SELECT id FROM memories WHERE key = ?", (kept.group(0),))
                    mid = self.store._exec(
                        "INSERT INTO memories(kind, text, importance, status, half_life_days, last_used_at, key, source, "
                        "section, created_at, updated_at) VALUES (?,?,4,'live',?,?,?,'migrated',?,?,?)",
                        ("procedure" if s in ("tools", "nova") else "fact", text, DEFAULT_HALF_LIFE[4], now,
                         kept.group(0) if kept and not taken else None, s, created, now)).lastrowid
                    ids.append(mid)
                    self._link(mid, None)
                    self._index(mid)
            for r in log_rows:
                act = {"replace": "refine", "remove": "forget"}.get(str(r.get("action")), str(r.get("action") or "add"))
                self.store._exec("INSERT INTO memory_log(ts, action, memory_id, old_text, new_text, source) "
                                 "VALUES (?,?,NULL,?,?,?)",
                                 (str(r.get("ts") or now), act, r.get("old"), r.get("new"),
                                  str(r.get("source") or "migrated")))
            if len(ids) != n_entries:
                raise RuntimeError(f"memory move: {n_entries} entries but {len(ids)} items")
            info = {"at": now, "entries": n_entries, "items": len(ids), "log_rows": len(log_rows),
                    "legacy": str(legacy)}
            self._log("migrate", None, None, f"{n_entries} entries from {len(files)} section files", "migrated")
            self.store.set_state(MIGRATED_KEY, info)
        log(f"  (memory moved into the database: {n_entries} entries became {len(ids)} items; the files stay as they "
            f"were, with a copy in {legacy.name})")
        return info

    def _legacy_copy(self, files: list[Path]) -> Path:
        """memory/legacy-<day>/ with a copy of every file, made whole or not at all."""
        legacy = self.dir / f"legacy-{today()}"
        if legacy.exists():
            return legacy
        tmp = self.dir / f".legacy-{os.getpid()}.partial"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        for f in files:
            if f.is_file():
                shutil.copy2(f, tmp / f.name)
        try:
            os.replace(tmp, legacy)
        except OSError:                          # another process made it first
            shutil.rmtree(tmp, ignore_errors=True)
        return legacy
