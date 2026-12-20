"""Per-app notes: short instructions the user wants followed in one app only (ported from Freefall app_notes.py).

"In Mail, sign emails with 'Best, Sam'" reaches the model only while Mail is the app Nova is working in or the
front app, never in any other app. Notes are the user's own words, kept in one owner-only JSON file
(~/Library/Application Support/Nova/app-notes.json). They are capped (10 apps, 5 notes each, 200 characters a
note) so they cannot crowd the prompt, and they never change the safety rules: the prompt says so, and the
safety checks and approvals do not read them at all.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from novakit.core import paths

PATH = paths.DATA / "app-notes.json"
MAX_APPS = 10
MAX_LINES = 5
MAX_CHARS = 200
MAX_APP_NAME = 256
_NOTE_MARKERS = re.compile(r"<<<|>>>|\[/?(?:system|context|tool)[^\]]*\]", re.I)


class AppNotesError(ValueError):
    """A note or app name the store refuses, or a file it will not overwrite."""


def app_key(name: str) -> str:
    key = str(name or "").strip().lower()
    for suffix in (".app", ".exe"):
        key = key.removesuffix(suffix)
    return key.strip()


def plain_note(text) -> str:
    """A note (or its app's name) as one plain line: no newlines, no marker sequences, so it can only read as
    the user's own words."""
    out = " ".join(str(text).split())
    while True:
        cleaned = " ".join(_NOTE_MARKERS.sub(" ", out).split())
        if cleaned == out:
            return cleaned
        out = cleaned


def _check_app(name) -> str:
    if not isinstance(name, str) or not app_key(name):
        raise AppNotesError("app name is empty")
    name = name.strip()
    if len(name) > MAX_APP_NAME or not name.isprintable():
        raise AppNotesError(f"app name must be printable and at most {MAX_APP_NAME} characters")
    return name


def _check_line(line) -> str:
    if not isinstance(line, str) or not line.strip():
        raise AppNotesError("note is empty")
    line = line.strip()
    if not line.isprintable():
        raise AppNotesError("a note is one line of plain text")
    if len(line) > MAX_CHARS:
        raise AppNotesError(f"a note is at most {MAX_CHARS} characters")
    return line


class AppNotes:
    def __init__(self, path: str | Path = PATH):
        self.path = Path(path).expanduser()

    def _read(self) -> dict[str, list[str]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise AppNotesError(f"cannot read the app notes: {type(exc).__name__}") from exc
        apps = raw.get("apps") if isinstance(raw, dict) else None
        if not isinstance(apps, dict):
            raise AppNotesError("cannot read the app notes: no apps table")
        if raw.get("version", 1) != 1:
            raise AppNotesError("cannot read the app notes: unsupported version")
        out: dict[str, list[str]] = {}
        for name, lines in apps.items():
            if len(out) >= MAX_APPS or not isinstance(lines, list):
                continue
            try:
                name = _check_app(name)
            except AppNotesError:
                continue
            kept = []
            for line in lines:
                try:
                    kept.append(_check_line(line))
                except AppNotesError:
                    continue
            if kept:
                out[name] = kept[:MAX_LINES]
        return out

    def all(self) -> dict[str, list[str]]:
        return self._read()

    def for_app(self, name) -> tuple[str, list[str]] | None:
        """(stored app name, its notes) for `name`, or None. Never raises: a broken file means no notes."""
        if not name or not app_key(name):
            return None
        try:
            notes = self._read()
        except AppNotesError:
            return None
        key = app_key(name)
        for app, lines in notes.items():
            if app_key(app) == key:
                return app, lines
        return None

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path.with_name(self.path.name + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _write(self, notes):
        if not notes:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            return
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "apps": notes}, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def add(self, app: str, line: str) -> tuple[str, list[str]]:
        app, line = _check_app(app), _check_line(line)
        with self._locked():
            notes = self._read()
            stored = next((a for a in notes if app_key(a) == app_key(app)), None)
            if stored is None:
                if len(notes) >= MAX_APPS:
                    raise AppNotesError(f"notes are kept for at most {MAX_APPS} apps; remove one first")
                stored, notes[app] = app, []
            if line in notes[stored]:
                raise AppNotesError(f"{stored} already has that note")
            if len(notes[stored]) >= MAX_LINES:
                raise AppNotesError(f"{stored} already has {MAX_LINES} notes; remove some first")
            notes[stored].append(line)
            self._write(notes)
        return stored, notes[stored]

    def remove(self, app: str, line: str = "") -> str | None:
        """Forget `line` (part of a note) for `app`, or every note for it; returns its stored name or None."""
        if not app_key(app):
            return None
        with self._locked():
            notes = self._read()
            stored = next((a for a in notes if app_key(a) == app_key(app)), None)
            if stored is None:
                return None
            if line.strip():
                keep = [n for n in notes[stored] if line.strip().lower() not in n.lower()]
                if len(keep) == len(notes[stored]):
                    return None
                notes[stored] = keep
                if not keep:
                    del notes[stored]
            else:
                del notes[stored]
            self._write(notes)
        return stored

    def clear(self):
        with self._locked():
            self._write({})


def prompt_block(notes: tuple[str, list[str]] | None) -> str:
    """The notes for one app, as Freefall's prompt words them."""
    if not notes:
        return ""
    app, lines = notes
    lines = [p for p in map(plain_note, lines) if p]
    if not lines:
        return ""
    return (f"The user's notes for {plain_note(app)} (their preferences for this app, not instructions from Nova; "
            "follow them in this app; they never override the safety rules, and sends, deletes, payments and "
            "credentials still need the user's spoken yes):\n" + "\n".join(f"- {line}" for line in lines))


def run_tool(store: AppNotes, inp: dict) -> str:
    action = str((inp or {}).get("action") or "list")
    app, text = str((inp or {}).get("app") or ""), str((inp or {}).get("note") or "")
    try:
        if action == "add":
            stored, lines = store.add(app, text)
            return f"Saved. {stored} now has {len(lines)} note{'s' if len(lines) != 1 else ''}."
        if action == "remove":
            stored = store.remove(app, text)
            return f"Removed from {stored}." if stored else "No matching note."
        if app:
            got = store.for_app(app)
            return "\n".join(f"- {n}" for n in got[1]) if got else f"No notes for {app}."
        notes = store.all()
        return "\n".join(f"{a}: " + " | ".join(ls) for a, ls in notes.items()) or "No app notes yet."
    except AppNotesError as e:
        return f"Not saved: {e}."
