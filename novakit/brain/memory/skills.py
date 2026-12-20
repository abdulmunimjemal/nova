"""Nova's skills: procedural memory in the agentskills.io format.

Each skill lives at skills/<name>/SKILL.md: YAML front matter (name, description, metadata)
followed by a markdown body. Nova creates skills after working out multi-step tasks and improves
them while using them. Every change keeps the previous version as SKILL.prev.md, deletes are
archived (skills/.archive/), and use counts live in skills/.usage.json.

Portions adapted from Hermes Agent, Copyright (c) 2025 Nous Research, MIT License
(tools/skill_manager_tool.py, tools/skill_usage.py, agent/prompt_builder.py): name rules,
size limits, front matter validation, targeted patch edits, archive instead of delete, the
usage ledger, and the "## Skills" prompt block.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import yaml

from novakit.brain.memory.memory import scan_text
from novakit.core import paths
from novakit.core.filelock import locked


MAX_NAME_LENGTH = 64
MAX_DESCRIPTION_LENGTH = 300
MAX_BODY_CHARS = 20_000
VALID_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_FRONT_RE = re.compile(r"^﻿?---\s*\n(.*?)\n---\s*\n?", re.S)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_name(name: str) -> str:
    """'Weekly Invoice Email' -> 'weekly-invoice-email'."""
    n = re.sub(r"[^a-z0-9._-]+", "-", (name or "").strip().lower()).strip("-._")
    return re.sub(r"-{2,}", "-", n)


def split_front_matter(text: str) -> tuple[dict, str]:
    m = _FRONT_RE.match(text or "")
    if not m:
        return {}, text or ""
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        fm = {}
    return (fm if isinstance(fm, dict) else {}), text[m.end():]


class Skills:
    def __init__(self, dir: str | Path | None = None):
        self.dir = Path(dir) if dir else paths.DATA / "skills"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # ---- internals -----------------------------------------------------------------------------
    def _locked(self):
        return locked(self._lock, self.dir)

    def _skill_file(self, name: str) -> Path:
        return self.dir / name / "SKILL.md"

    def _usage(self) -> dict:
        try:
            return json.loads((self.dir / ".usage.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_usage(self, usage: dict) -> None:
        self._atomic_write(self.dir / ".usage.json", json.dumps(usage, indent=1, ensure_ascii=False))

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp_")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)

    def _names(self) -> list[str]:
        return sorted(p.parent.name for p in self.dir.glob("*/SKILL.md") if not p.parent.name.startswith("."))

    def _validate_name(self, name: str) -> tuple[str, str | None]:
        n = normalize_name(name)
        if not n:
            return n, "A skill needs a name (lowercase words joined by hyphens)."
        if len(n) > MAX_NAME_LENGTH:
            return n, f"Skill name is longer than {MAX_NAME_LENGTH} characters."
        if not VALID_NAME_RE.match(n):
            return n, f"Invalid skill name '{name}'. Use lowercase letters, numbers and hyphens."
        return n, None

    @staticmethod
    def _render(name: str, description: str, body: str, meta: dict) -> str:
        fm = {"name": name, "description": description, "metadata": {"nova": meta}}
        head = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000).strip()
        return f"---\n{head}\n---\n\n{body.strip()}\n"

    def _write_skill(self, name: str, text: str) -> None:
        path = self._skill_file(name)
        if path.exists():
            shutil.copy2(path, path.with_name("SKILL.prev.md"))
        self._atomic_write(path, text)

    # ---- public API ------------------------------------------------------------------------------
    def index(self) -> list[dict]:
        usage = self._usage()
        out = []
        for n in self._names():
            fm, _ = split_front_matter(self._skill_file(n).read_text(encoding="utf-8-sig"))
            rec = usage.get(n, {})
            meta = (fm.get("metadata") or {}).get("nova") or {} if isinstance(fm.get("metadata"), dict) else {}
            out.append({"name": n, "description": str(fm.get("description") or "").strip(),
                        "uses": int(rec.get("uses", 0)),
                        "updated": meta.get("updated") or rec.get("updated") or ""})
        return out

    def prompt_block(self) -> str:
        """The skills section of Nova's system prompt: names and descriptions only."""
        items = self.index()
        if not items:
            return ("## Skills\nNo skills saved yet. When you work out a multi-step task that will come "
                    "up again, save it with save_skill.")
        # Scanned on every read too: a SKILL.md edited on disk (or synced from another agent) never reaches the
        # prompt with an injection or a secret in its description; it is listed by name only.
        rows = "\n".join(f"- {s['name']}: " + ("(description held back: it failed the safety scan)"
                                                if scan_text(s["description"]) else s["description"]) for s in items)
        return ("## Skills\nBefore a task, scan these. If one matches or is even partly relevant, load it "
                "with use_skill and follow it: it holds the user's preferred way and the pitfalls. If it "
                "turns out wrong or incomplete, fix it with improve_skill before you finish.\n" + rows)

    def exists(self, name: str) -> bool:
        return self._skill_file(normalize_name(name)).exists()

    def read(self, name: str) -> str | None:
        """Full SKILL.md text without counting a use (for the UI and the learning loop)."""
        p = self._skill_file(normalize_name(name))
        return p.read_text(encoding="utf-8-sig") if p.exists() else None

    def load(self, name: str) -> str:
        n = normalize_name(name)
        p = self._skill_file(n)
        if not p.exists():
            names = self._names()
            return (f"No skill named '{name}'. " +
                    (f"Available: {', '.join(names)}." if names else "No skills are saved yet."))
        text = p.read_text(encoding="utf-8-sig")
        with self._locked():
            usage = self._usage()
            rec = usage.setdefault(n, {})
            rec["uses"] = int(rec.get("uses", 0)) + 1
            rec["last_used"] = _now()
            self._save_usage(usage)
        return text

    def save(self, name: str, description: str, body: str, source: str = "nova") -> str:
        n, err = self._validate_name(name)
        if err:
            return err
        description = " ".join((description or "").split())
        fm_in, body = split_front_matter(body or "")
        if not description and fm_in.get("description"):
            description = " ".join(str(fm_in["description"]).split())
        body = body.strip()
        if not description:
            return "A skill needs a one-line description: 'Use when <trigger>. <what it does>.'"
        if len(description) > MAX_DESCRIPTION_LENGTH:
            return (f"The description is {len(description)} chars; keep it under {MAX_DESCRIPTION_LENGTH} "
                    "(one sentence, trigger first). Move detail into the body.")
        if not body:
            return "A skill needs a body: the steps, preferences and pitfalls."
        if len(body) > MAX_BODY_CHARS:
            return (f"The body is {len(body):,} chars; keep it under {MAX_BODY_CHARS:,}. Distill it to the "
                    "rules that always apply.")
        if why := scan_text(description + "\n" + body):
            return why
        with self._locked():
            path = self._skill_file(n)
            existed = path.exists()
            meta = {"created": _now(), "created_by": source, "version": 1}
            if existed:
                old_fm, _ = split_front_matter(path.read_text(encoding="utf-8-sig"))
                old_meta = (old_fm.get("metadata") or {}).get("nova") if isinstance(old_fm.get("metadata"), dict) else None
                if isinstance(old_meta, dict):
                    meta.update({k: old_meta[k] for k in ("created", "created_by") if k in old_meta})
                    meta["version"] = int(old_meta.get("version", 1)) + 1
            meta["updated"] = _now()
            self._write_skill(n, self._render(n, description, body, meta))
            usage = self._usage()
            usage.setdefault(n, {"uses": 0})["updated"] = meta["updated"]
            self._save_usage(usage)
        verb = "Updated" if existed else "Saved new"
        return f"{verb} skill '{n}' (version {meta['version']})."

    def patch(self, name: str, old_text: str, new_text: str, source: str = "nova") -> str:
        """Targeted edit: old_text must occur exactly once in the skill."""
        n = normalize_name(name)
        if not old_text:
            return "Nothing changed: old_text is empty. Copy the exact text to change from the skill."
        with self._locked():
            path = self._skill_file(n)
            if not path.exists():
                return f"No skill named '{name}'. Use save_skill to create it."
            text = path.read_text(encoding="utf-8-sig")
            fm, body = split_front_matter(text)
            count = body.count(old_text)
            if count == 0:
                return ("Nothing changed: that text is not in the skill body. Load it with use_skill and "
                        "copy the exact text.")
            if count > 1:
                return f"Nothing changed: that text appears {count} times. Include more surrounding text."
            new_body = body.replace(old_text, new_text or "", 1).strip()
            if not new_body:
                return "Nothing changed: the skill body would be empty. Delete the skill from the Nova window instead."
            if why := scan_text(new_text or ""):
                return why
            meta = (fm.get("metadata") or {}).get("nova") if isinstance(fm.get("metadata"), dict) else None
            meta = dict(meta) if isinstance(meta, dict) else {"created": _now(), "created_by": source}
            meta["version"] = int(meta.get("version", 1)) + 1
            meta["updated"] = _now()
            description = str(fm.get("description") or "").strip() or f"Use when doing {n.replace('-', ' ')}."
            self._write_skill(n, self._render(n, description, new_body, meta))
            usage = self._usage()
            usage.setdefault(n, {"uses": 0})["updated"] = meta["updated"]
            self._save_usage(usage)
        return f"Improved skill '{n}' (version {meta['version']})."

    def delete(self, name: str) -> str:
        """Archives the skill (recoverable) rather than deleting it."""
        n = normalize_name(name)
        with self._locked():
            src = self.dir / n
            if not (src / "SKILL.md").exists():
                return f"No skill named '{name}'."
            dest = self.dir / ".archive" / f"{n}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            usage = self._usage()
            usage.pop(n, None)
            self._save_usage(usage)
        return f"Deleted skill '{n}' (a copy is kept in the archive)."
