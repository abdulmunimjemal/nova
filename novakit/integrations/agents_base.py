"""What every other agent's memory files share: secret paths that are never read, text and hashes, safe writes, and the Agent base class."""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import tempfile
from pathlib import Path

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
        with contextlib.suppress(OSError):
            os.unlink(tmp)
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

    def __init__(self, root: Path, workspace: Path | None = None, home: Path | None = None, env: dict | None = None):
        self.root = Path(root)
        self.workspace = Path(workspace) if workspace else self.root
        self.home = Path(home) if home else REAL_HOME      # where its command line tool is looked for
        self.path = None if env is None else env.get("PATH", "")   # the PATH it is looked for in (None: Nova's own)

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
