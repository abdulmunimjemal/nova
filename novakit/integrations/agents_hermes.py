"""Hermes: reading and writing its memory file, its config and its skills."""
from __future__ import annotations

import fcntl
import os
import re
import shutil
import sqlite3
from pathlib import Path
from novakit.integrations.agents_base import (
    Agent,
    HERMES_DELIM,
    atomic_write,
    first_sentences,
    read_text,
    strip_tag,
)


class Hermes(Agent):
    name, label = "hermes", "Hermes"

    def files(self):
        m = self.root / "memories"
        return {"user": m / "USER.md", "notes": m / "MEMORY.md"}

    def config(self) -> dict:
        """The memory section of config.yaml only (limits and on/off). Nothing else is kept. Cached by file date."""
        out = {"memory_char_limit": 2200, "user_char_limit": 1375, "memory_enabled": True,
               "user_profile_enabled": True}
        p = self.root / "config.yaml"
        try:
            stamp = (p.stat().st_mtime_ns, p.stat().st_size)
        except OSError:
            return out
        cached = getattr(self, "_cfg_cache", None)
        if cached and cached[0] == stamp:
            return dict(cached[1])
        try:
            import yaml
            mem = (yaml.safe_load(read_text(p, self.root)) or {}).get("memory")
        except Exception:
            mem = None
        if isinstance(mem, dict):
            for k in out:
                if k in mem:
                    v = mem[k]
                    try:
                        out[k] = int(v) if k.endswith("limit") else str(v).strip().lower() not in ("false", "0", "no", "off")
                    except (TypeError, ValueError):
                        pass
        self._cfg_cache = (stamp, dict(out))
        return out

    def limit(self, store: str) -> int:
        c = self.config()
        return int(c["user_char_limit"] if store == "user" else c["memory_char_limit"])

    def enabled_store(self, store: str) -> bool:
        c = self.config()
        return bool(c["user_profile_enabled"] if store == "user" else c["memory_enabled"])

    @staticmethod
    def parse(raw: str) -> list[str]:
        return list(dict.fromkeys(e for e in (x.strip() for x in raw.split(HERMES_DELIM)) if e))

    def read(self, store):
        p = self.files()[store]
        if not p.exists():
            return []
        try:
            return self.parse(read_text(p, self.root))
        except (OSError, UnicodeDecodeError):
            return None

    def _lock(self, path: Path):
        """Hermes's own lock: exclusive flock on <file>.lock, created 0600, never through a symlink."""
        lock_path = path.with_suffix(path.suffix + ".lock")
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lock_path, flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    @staticmethod
    def _changed(entries: list[str], ops: list[tuple], limit: int) -> tuple[list[str], list[str]]:
        """(the entries after these changes, one status per change). A change over the limit is left out."""
        out, work = [], list(entries)
        for op in ops:
            if op[0] == "add":
                t = op[1].strip()
                if t in work:
                    out.append("present")
                elif len(HERMES_DELIM.join(work + [t])) > limit:
                    out.append("full")
                else:
                    work.append(t)
                    out.append("ok")
            elif op[0] == "replace":
                old, new = op[1].strip(), op[2].strip()
                if old not in work:
                    out.append("gone")
                    continue
                trial = list(dict.fromkeys(new if e == old else e for e in work))
                if len(HERMES_DELIM.join(trial)) > limit:
                    out.append("full")
                else:
                    work = trial
                    out.append("ok")
            elif op[0] == "remove":
                old = op[1].strip()
                if old in work:
                    work = [e for e in work if e != old]
                    out.append("ok")
                else:
                    out.append("gone")
        return work, out

    def apply(self, store, ops):
        path = self.files()[store]
        if not self.enabled_store(store):
            return ["store off"] * len(ops)
        path.parent.mkdir(parents=True, exist_ok=True)
        limit = self.limit(store)
        fd = self._lock(path)
        try:
            if path.exists():
                try:
                    entries = self.parse(read_text(path, self.root))
                except (OSError, UnicodeDecodeError):
                    return ["unreadable"] * len(ops)
            else:
                entries = []
            if any(len(e) > limit for e in entries):        # free text without delimiters: Hermes refuses too
                return ["drift"] * len(ops)
            work, out = self._changed(entries, ops, limit)
            if work != entries:
                atomic_write(path, HERMES_DELIM.join(work))
            return out
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def supersede(self, store, old, new_text):
        short = first_sentences(strip_tag(old), 80)
        return [("add", f"{new_text} (newer than: {short})")]

    def bundled(self) -> set[str]:
        p = self.root / "skills" / ".bundled_manifest"
        try:
            return {ln.split(":", 1)[0].strip() for ln in read_text(p, self.root).splitlines() if ln.strip()}
        except (OSError, UnicodeDecodeError):
            return set()

    def skill_files(self):
        base = self.root / "skills"
        if not base.is_dir():
            return []
        bundled = self.bundled()
        out = []
        for p in sorted(base.rglob("SKILL.md")):
            rel = p.relative_to(base).parts
            if any(x.startswith(".") for x in rel):
                continue
            out.append((p.parent.name, p, p.parent.name not in bundled))
        return out

    def cli(self):
        for c in (self.home / ".local" / "bin" / "hermes", self.root / "hermes-agent" / ".hermes" / "bin" / "hermes"):
            if c.exists() and os.access(c, os.X_OK):
                return str(c)
        return shutil.which("hermes", path=self.path)

    def ask_command(self, cli, cfg, seconds):
        # chat -Q without a terminal: the answer only on stdout, session id on stderr, and risky commands are
        # denied (approvals.single_query_mode defaults to deny). Never -z: that one auto-approves.
        return [cli, "chat", "--query-file", "-", "-Q", "--source", "nova",
                "--max-turns", str(int(cfg.get("max_turns") or 60)), "--run-budget", str(int(seconds))]

    def parse_answer(self, out, err):
        m = re.search(r"session_id:\s*(\S+)", err or "")
        return (out or "").strip(), (m.group(1) if m else "")

    def extra_status(self):
        """Session count from state.db, read-only; no message is read."""
        db = self.root / "state.db"
        if not db.exists():
            return {}
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
            try:
                n = con.execute("select count(*) from sessions").fetchone()[0]
            finally:
                con.close()
            return {"sessions": int(n)}
        except Exception:
            return {}
