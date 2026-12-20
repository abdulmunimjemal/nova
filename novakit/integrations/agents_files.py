"""Hermes Agent and OpenClaw on this Mac: where their files are, and reading and writing them in their own format.

Their secrets are never opened: auth.json, .env, credentials, tokens, gateway and channel files, OpenClaw's
openclaw.json and its sqlite stores are refused by read_text. From Hermes's config.yaml only the memory
section (limits) is kept.

Their formats (read from their source, December 2026):
- Hermes (~/.hermes, or HERMES_HOME, or ~/.hermes/profiles/<active_profile>): memories/MEMORY.md (its own
  notes, 2200 chars) and memories/USER.md (who the user is, 1375 chars); limits from config.yaml
  memory.memory_char_limit / user_char_limit. Entries are joined by "\\n§\\n". Every write takes an exclusive
  fcntl.flock on "<file>.lock" (MEMORY.md.lock), re-reads the file, refuses when it cannot read it or when one
  entry is longer than the whole limit (free text), then writes a temp file and renames it. Skills:
  skills/<category>/<name>/SKILL.md; the ones it ships with are listed in skills/.bundled_manifest.
- OpenClaw (~/.openclaw/workspace, or OPENCLAW_WORKSPACE_DIR, OPENCLAW_STATE_DIR/workspace,
  ~/.openclaw-<OPENCLAW_PROFILE>/workspace, legacy ~/.clawdbot/workspace): free Markdown USER.md (capped at
  4000 chars in its prompt) and MEMORY.md (20000), daily notes memory/YYYY-MM-DD.md (append only). It has no
  memory-write tool or lock for outside writers; its index re-reads changed files by itself. When writing is
  on, Nova writes only inside its own "## From Nova" section, atomically, re-checking the file did not change.

What may be written and when is decided in novakit/integrations/agents_sync.py; here is only how.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from novakit.core import paths

REAL_HOME = Path(os.path.expanduser("~"))       # tests never write under the real home (see _may_write)

HERMES_DELIM = "\n§\n"
TAGS = {"nova": "[Nova]", "hermes": "[Hermes]", "openclaw": "[OpenClaw]"}
LABELS = {"nova": "Nova", "hermes": "Hermes", "openclaw": "OpenClaw"}
_TAG_RE = re.compile(r"^\[(nova|hermes|openclaw)\]\s*", re.I)
_NEWER_RE = re.compile(r"\s*\(newer than: .*\)\s*$", re.S)
SECTION = "## From Nova"
SECTION_NOTE = ("<!-- Nova keeps the lines below in sync with its own memory. Your own lines elsewhere in this "
                "file are never changed by Nova. -->")
OPENCLAW_USER_CAP = 4000
OPENCLAW_MEMORY_CAP = 20000

# Files and folders that hold keys, tokens or chat credentials. Nothing in this module opens them.
SECRET_NAMES = {
    "auth.json", "auth.lock", ".env", "gateway-connections.json", "gateway_state.json", "gateway.lock",
    "channel_directory.json", "install_id", "log_hash_salt", "models_dev_cache.etag", "openclaw.json",
    "clawdbot.json", "moltbot.json", "auth-profiles.json", "oauth.json", "creds.json", "credentials.json",
    "shell-hooks-allowlist.json", "config.yaml.bak",
}
SECRET_DIRS = {"credentials", "pairing", "bot_relay", "gateway", "platforms", "pending_messages", "runtime",
               "shared", "secrets", "keys", "vault", ".openclaw.update-captures", "agents", "state"}
SECRET_SUFFIXES = (".sqlite", ".sqlite-wal", ".sqlite-shm", ".key", ".pem", ".token")


class SecretPathError(PermissionError):
    pass


def is_secret_path(path: Path, root: Path | None = None) -> bool:
    p = Path(path)
    name = p.name.lower()
    if name in SECRET_NAMES or name.startswith(".env") or name.endswith(SECRET_SUFFIXES):
        return True
    try:
        parts = p.relative_to(root).parts[:-1] if root else p.parts[:-1]
    except ValueError:
        parts = p.parts[:-1]
    return any(x.lower() in SECRET_DIRS for x in parts)


def read_text(path: Path, root: Path | None = None) -> str:
    """The only way this module reads another agent's files. Strict UTF-8 (a BOM is dropped)."""
    if is_secret_path(path, root):
        raise SecretPathError(f"refused to read {Path(path).name}")
    return Path(path).read_text(encoding="utf-8-sig")


def text_hash(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()


def tag_of(text: str) -> str | None:
    m = _TAG_RE.match(text or "")
    return m.group(1).lower() if m else None


def strip_tag(text: str) -> str:
    return _NEWER_RE.sub("", _TAG_RE.sub("", (text or "").strip())).strip()


_FOLD = str.maketrans({**dict.fromkeys("\"`\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f", "'"),
                       **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")})


def key(text: str) -> str:
    """The identity of a fact across agents: no tag, folded quotes, dashes, spaces and case."""
    return " ".join(strip_tag(text).translate(_FOLD).split()).lower().rstrip(".")


def atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = 0o600
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".nova_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def first_sentences(text: str, limit: int = 280) -> str:
    t = " ".join(re.sub(r"[#*_`>|]+", " ", text or "").split())
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[: end + 1] if end > 60 else cut.rsplit(" ", 1)[0] + "...").strip()


class Agent:
    name = ""
    label = ""
    stores = ("user", "notes")

    def __init__(self, root: Path, workspace: Path | None = None):
        self.root = Path(root)
        self.workspace = Path(workspace) if workspace else self.root

    def files(self) -> dict[str, Path]:
        raise NotImplementedError

    def watch_paths(self) -> list[Path]:
        return list(self.files().values()) + [p for _, p, _ in self.skill_files()]

    def read(self, store: str) -> list[str] | None:
        """Entries in one store, or None when it exists but cannot be read now."""
        raise NotImplementedError

    def apply(self, store: str, ops: list[tuple]) -> list[str]:
        """Runs add / replace / remove on Nova's own entries; returns one status per op (ok, full, gone...)."""
        raise NotImplementedError

    def supersede(self, store: str, old: str, new_text: str) -> list[tuple]:
        return [("add", new_text)]

    def skill_files(self) -> list[tuple[str, Path, bool]]:
        return []

    def cli(self) -> str | None:
        return None

    def ask_command(self, cli: str, cfg: dict, seconds: int) -> list[str]:
        raise NotImplementedError

    def parse_answer(self, out: str, err: str) -> tuple[str, str]:
        return out.strip(), ""

    def extra_status(self) -> dict:
        return {}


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
        for c in (REAL_HOME / ".local" / "bin" / "hermes", self.root / "hermes-agent" / ".hermes" / "bin" / "hermes"):
            if c.exists() and os.access(c, os.X_OK):
                return str(c)
        return shutil.which("hermes")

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

    def skill_dirs(self) -> list[Path]:
        return [self.workspace / "skills", self.workspace / ".agents" / "skills", self.root / "skills"]

    def skill_files(self):
        out, seen = [], set()
        for d in self.skill_dirs():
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
        return shutil.which("openclaw")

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


# ---- finding them --------------------------------------------------------------------------------------------
def find_hermes(home: Path, env: dict, configured: str = "") -> Hermes | None:
    cands = []
    if configured:
        cands.append(Path(os.path.expanduser(configured)))
    if (env.get("HERMES_HOME") or "").strip():
        cands.append(Path(os.path.expanduser(env["HERMES_HOME"].strip())))
    base = home / ".hermes"
    try:
        prof = (base / "active_profile").read_text(encoding="utf-8").strip()
    except OSError:
        prof = ""
    if prof and prof != "default" and re.match(r"^[A-Za-z0-9._-]+$", prof):
        cands.append(base / "profiles" / prof)
    cands.append(base)
    for c in cands:
        if c.is_dir() and ((c / "memories").is_dir() or (c / "config.yaml").exists() or (c / "SOUL.md").exists()):
            return Hermes(c)
    return None


def find_openclaw(home: Path, env: dict, configured: str = "") -> OpenClaw | None:
    """Workspace order from OpenClaw's src/agents/workspace-default-path.ts, then the legacy names.
    openclaw.json is never read (it can hold keys): a custom agents.defaults.workspace goes in agents.openclaw.home."""
    cands: list[tuple[Path, Path]] = []
    if configured:
        p = Path(os.path.expanduser(configured))
        cands += [(p.parent if p.name == "workspace" else p, p), (p, p / "workspace")]
    if (env.get("OPENCLAW_WORKSPACE_DIR") or "").strip():
        w = Path(os.path.expanduser(env["OPENCLAW_WORKSPACE_DIR"].strip()))
        cands.append((w.parent, w))
    if (env.get("OPENCLAW_STATE_DIR") or "").strip():
        s = Path(os.path.expanduser(env["OPENCLAW_STATE_DIR"].strip()))
        cands.append((s, s / "workspace"))
    prof = (env.get("OPENCLAW_PROFILE") or "").strip()
    if prof and prof != "default" and re.match(r"^[A-Za-z0-9._-]+$", prof):
        cands.append((home / f".openclaw-{prof}", home / f".openclaw-{prof}" / "workspace"))
    cands += [(home / ".openclaw", home / ".openclaw" / "workspace"),
              (home / ".clawdbot", home / ".clawdbot" / "workspace"),
              (home / ".moltbot", home / ".moltbot" / "workspace"),
              (home / ".openclaw", home / "openclaw"), (home / ".clawdbot", home / "clawd")]
    marks = ("AGENTS.md", "SOUL.md", "USER.md", "MEMORY.md", "IDENTITY.md")
    for root, ws in cands:
        if ws.is_dir() and (any((ws / m).exists() for m in marks) or (ws / "memory").is_dir()):
            return OpenClaw(root, ws)
    return None
