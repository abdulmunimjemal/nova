"""OpenClaw: reading and writing its user and memory files and its skills."""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from novakit.core import paths
from novakit.integrations.agents_base import (
    Agent,
    OPENCLAW_MEMORY_CAP,
    OPENCLAW_USER_CAP,
    SECTION,
    SECTION_NOTE,
    atomic_write,
    first_sentences,
    read_text,
    strip_tag,
    text_hash,
)


class OpenClaw(Agent):
    name, label = "openclaw", "OpenClaw"

    def files(self):
        return {"user": self.workspace / "USER.md", "notes": self.workspace / "MEMORY.md"}

    def cap(self, store: str) -> int:
        return OPENCLAW_USER_CAP if store == "user" else OPENCLAW_MEMORY_CAP

    @staticmethod
    def split(raw: str) -> tuple[list[str], int, int]:
        """(lines, start, end) of Nova's section: lines[start:end] belong to Nova (start == -1: none)."""
        lines = raw.splitlines()
        start = next((i for i, ln in enumerate(lines) if ln.strip().lower().startswith(SECTION.lower())), -1)
        if start < 0:
            return lines, -1, -1
        end = next((j for j in range(start + 1, len(lines)) if lines[j].startswith("## ")
                    or lines[j].startswith("# ")), len(lines))
        return lines, start, end

    @staticmethod
    def _facts(lines: list[str]) -> list[str]:
        out, para = [], []

        def flush():
            if para:
                t = " ".join(para).strip()
                if len(t.split()) >= 3:
                    out.append(t)
                para.clear()

        in_comment = False
        for ln in lines:
            s = ln.strip()
            if in_comment:
                in_comment = "-->" not in s
                continue
            if s.startswith("<!--"):
                flush()
                in_comment = "-->" not in s
                continue
            if not s or s.startswith("#") or s.startswith("```") or s.startswith("|"):
                flush()
                continue
            if (s.startswith("_") and s.endswith("_")) or (s.startswith("*") and s.endswith("*") and not s.startswith("* ")):
                flush()                                     # italic template hints
                continue
            m = re.match(r"^[-*+]\s+(?:\[[ xX]\]\s+)?(.*)$", s)
            if m:
                flush()
                item = m.group(1).strip()
                f = re.match(r"^\*\*(.+?):?\*\*:?\s*(.*)$", item)       # - **Name:** value
                if f:
                    label, value = f.group(1).strip().rstrip(":"), f.group(2).strip()
                    if not value or value.startswith(("_(", "(")) or (value.startswith("_") and value.endswith("_")):
                        continue
                    item = f"{label}: {value}"
                item = re.sub(r"\s*\[score=[^\]]*\]\s*$", "", item).strip()    # dreaming promotion suffix
                if item:
                    out.append(item)
                continue
            para.append(s)
        flush()
        return out

    def read(self, store):
        p = self.files()[store]
        if not p.exists():
            return []
        try:
            raw = read_text(p, self.root)
        except (OSError, UnicodeDecodeError):
            return None
        lines, a, b = self.split(raw)
        mine = lines[a:b] if a >= 0 else []
        theirs = lines[:a] + lines[b:] if a >= 0 else lines
        return self._facts(theirs) + [m.group(1).strip() for m in
                                      (re.match(r"^- (\[(?:Nova|Hermes|OpenClaw)\].*)$", ln.strip()) for ln in mine) if m]

    lock_dir: Path | None = None             # set by the Bridge: Nova's own data folder

    def _lock_path(self, path: Path) -> Path:
        d = self.lock_dir or (paths.DATA / "agents" / "locks")
        d.mkdir(parents=True, exist_ok=True)
        return d / ("openclaw-" + text_hash(str(path))[:12] + ".lock")

    @staticmethod
    def _render(lines: list[str], a: int, b: int, work: list[str]) -> str:
        block = [SECTION, SECTION_NOTE] + [f"- {e}" for e in work]
        if a >= 0:
            new_lines = lines[:a] + block + ([""] if b < len(lines) else []) + lines[b:]
        else:
            new_lines = lines + ([""] if lines and lines[-1].strip() else []) + block
        return "\n".join(new_lines).rstrip("\n") + "\n"

    @staticmethod
    def _changed(mine: list[str], ops: list[tuple]) -> tuple[list[str], list[str]]:
        """(Nova's lines after these changes, one status per change)."""
        work, out = list(mine), []
        for op in ops:
            if op[0] == "add":
                t = " ".join(op[1].split())
                if t in work:
                    out.append("present")
                else:
                    work.append(t)
                    out.append("ok")
            elif op[0] in ("replace", "remove"):
                old = " ".join(op[1].split())
                if old not in work:
                    out.append("gone")
                elif op[0] == "remove":
                    work.remove(old)
                    out.append("ok")
                else:
                    new = " ".join(op[2].split())
                    work = list(dict.fromkeys(new if e == old else e for e in work))
                    out.append("ok")
        return work, out

    def apply(self, store, ops):
        path = self.files()[store]
        cap = self.cap(store)
        with open(self._lock_path(path), "a") as lk:      # Nova's own processes; OpenClaw has no outside lock
            fcntl.flock(lk, fcntl.LOCK_EX)
            for _attempt in range(3):
                try:
                    st = path.stat() if path.exists() else None
                    raw = read_text(path, self.root) if st else ""
                except (OSError, UnicodeDecodeError):
                    return ["unreadable"] * len(ops)
                lines, a, b = self.split(raw)
                mine = [ln[2:].strip() for ln in (lines[a + 1:b] if a >= 0 else []) if ln.startswith("- ")]
                work, out = self._changed(mine, ops)
                text = self._render(lines, a, b, work)
                while len(text) > cap:
                    # over the cap: this run's newest adds wait (they are tried again next time)
                    adds = [i for i, s in enumerate(out) if s == "ok" and ops[i][0] == "add"]
                    if not adds:
                        break
                    i = adds[-1]
                    work.remove(" ".join(ops[i][1].split()))
                    out[i] = "full"
                    text = self._render(lines, a, b, work)
                if work == mine:
                    return out
                if len(text) > cap:
                    return ["full" if s == "ok" else s for s in out]
                now = path.stat() if path.exists() else None
                if (now is not None) != (st is not None) or (now and st and (now.st_mtime_ns, now.st_size)
                                                             != (st.st_mtime_ns, st.st_size)):
                    continue                                 # changed while we worked: read it again
                atomic_write(path, text, None if st else 0o644)
                return out
            return ["busy"] * len(ops)

    def supersede(self, store, old, new_text):
        """OpenClaw's convention for new information is an append-only line in today's daily note."""
        day = datetime.now()
        p = self.workspace / "memory" / f"{day:%Y-%m-%d}.md"
        line = (f"- {day:%H:%M} [Nova] Update: {strip_tag(new_text)} This replaces an earlier note: "
                f"\"{first_sentences(strip_tag(old), 120)}\"\n")
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass
        return [("add", new_text)]

    def skill_files(self):
        out, seen = [], set()
        for d in (self.workspace / "skills", self.workspace / ".agents" / "skills", self.root / "skills"):
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*/SKILL.md")):
                n = p.parent.name
                if n.startswith(".") or n in seen:
                    continue
                seen.add(n)
                out.append((n, p, True))
        return out

    def cli(self):
        return shutil.which("openclaw", path=self.path)

    def ask_command(self, cli, cfg, seconds):
        return [cli, "agent", "--agent", str(cfg.get("agent_id") or "main"), "--message-file", "-", "--json",
                "--timeout", str(int(seconds))]

    def parse_answer(self, out, err):
        try:
            data = json.loads(out)
        except ValueError:
            return (out or "").strip(), ""
        res = data.get("result") if isinstance(data, dict) else None
        pay = (res or data).get("payloads") if isinstance(res or data, dict) else None
        texts = []
        for p in pay or []:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                texts.append(p["text"])
            elif isinstance(p, str):
                texts.append(p)
        final = (data.get("final") if isinstance(data, dict) else None) or "\n\n".join(texts)
        sid = ""
        if isinstance(data, dict):
            sid = str(data.get("sessionId") or ((res or {}).get("meta") or {}).get("sessionId") or "")
        return str(final or out).strip(), sid
