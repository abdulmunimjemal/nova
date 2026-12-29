"""Corrections for words the speech recognizer keeps getting wrong (names, companies, products).

Each correction is learned once and applied to every transcript before Nova reads it, so the same
mistake never reaches the model twice. Stored in ~/Library/Application Support/Nova/hearing.json.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from novakit.brain.memory import words

PATH = Path.home() / "Library/Application Support/Nova/hearing.json"
SEED: dict = {}      # nothing built in: every user teaches their own names (Nova learns them by voice)


class Hearing:
    def __init__(self, path: Path = PATH):
        self.path = Path(path)
        self.lock = threading.Lock()
        try:
            self.fixes = json.loads(self.path.read_text())
        except Exception:
            self.fixes = dict(SEED)
            self._save()
        self._compile()
        words.live(self, self.path)

    def scrub(self, req) -> int:
        """Forgetting: fixes that hold what went are dropped (words.WordsStore)."""
        with self.lock:
            self.fixes, n = words.scrub_value(self.fixes, req.matches)
            if n:
                self._save()
                self._compile()
            return n

    def holds(self, matches) -> int:
        return words.scrub_value(self.fixes, matches)[1]

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.fixes, indent=1, ensure_ascii=False))
        tmp.replace(self.path)

    def _compile(self):
        keys = sorted(self.fixes, key=len, reverse=True)
        self.rx = re.compile(r"(?<![\w])(" + "|".join(r"\s+".join(map(re.escape, k.split())) for k in keys) + r")(?![\w])",
                             re.I) if keys else None
        self.lower = {k.lower(): v for k, v in self.fixes.items()}

    def apply(self, text: str) -> str:
        if not self.rx or not text:
            return text
        return self.rx.sub(lambda m: self.lower.get(" ".join(m.group(0).lower().split()), m.group(0)), text)

    def add(self, heard: str, meant: str) -> str:
        heard, meant = " ".join(str(heard).split()), " ".join(str(meant).split())
        if not heard or not meant or heard.lower() == meant.lower():
            return "Nothing to fix."
        if len(heard) < 3 or heard.lower() in {"the", "and", "you", "yes", "no", "nova"}:
            return "That word is too common to replace everywhere."
        with self.lock:
            self.fixes[heard.lower()] = meant
            self._save()
            self._compile()
        return f'From now on "{heard}" is heard as "{meant}".'

    def remove(self, heard: str) -> str:
        with self.lock:
            if self.fixes.pop(" ".join(str(heard).lower().split()), None) is None:
                return "I had no such correction."
            self._save()
            self._compile()
        return f'Removed the correction for "{heard}".'
