"""Skill packs: community or company collections of skills in the agentskills.io format (folders with a SKILL.md),
installed from a git repository (https) or a local folder into DATA/skills/.packs/<pack>/. Nova only reads them:
nothing in a pack is ever run. Skills whose metadata names apps or sites teach Nova how to work in those apps
(novakit/hands/app_tips.py); the rest are listed for use_skill like the user's own skills would be.

Every SKILL.md is scanned when the pack is installed and again whenever it is read; a pack holding text that
looks like an injection or a secret is refused as a whole."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from novakit.brain.memory.memory import threat_reason
from novakit.core import paths

MAX_PACK_FILES = 400
MAX_SKILL_BYTES = 60_000
_NAME_RE = re.compile(r"[^a-z0-9._-]+")


def packs_dir() -> Path:
    return paths.data_dir() / "skills" / ".packs"


def _pack_name(source: str) -> str:
    tail = source.rstrip("/").rsplit("/", 1)[-1]
    tail = tail[:-4] if tail.endswith(".git") else tail
    return _NAME_RE.sub("-", tail.lower()).strip("-.") or "pack"


def _check(folder: Path) -> tuple[list[str], str | None]:
    """(skill names, refusal reason or None) for a pack folder."""
    files = [p for p in folder.rglob("SKILL.md") if ".git" not in p.parts]
    if not files:
        return [], "it has no skills (no SKILL.md files)."
    if len(files) > MAX_PACK_FILES:
        return [], f"it has more than {MAX_PACK_FILES} skills."
    names = []
    for f in files:
        if f.is_symlink():
            return [], f"{f.relative_to(folder)} is a link."
        if f.stat().st_size > MAX_SKILL_BYTES:
            return [], f"{f.relative_to(folder)} is too large."
        text = f.read_text(encoding="utf-8-sig", errors="replace")
        if why := threat_reason(text):
            return [], f"{f.relative_to(folder)} {why}."
        names.append(f.parent.name)
    return sorted(names), None


def install(source: str) -> str:
    """Install a pack from an https git URL or a local folder. A pack of the same name is replaced."""
    source = (source or "").strip()
    if not source:
        return "Say where the skills are: a git link (https) or a folder."
    dest = packs_dir() / _pack_name(source)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "pack"
        if source.startswith("https://"):
            try:
                r = subprocess.run(["git", "clone", "--depth", "1", "--quiet", source, str(work)],
                                   capture_output=True, text=True, timeout=120,
                                   env={"GIT_TERMINAL_PROMPT": "0", "PATH": "/usr/bin:/bin:/opt/homebrew/bin"})
            except (OSError, subprocess.TimeoutExpired) as e:
                return f"Could not download the skills ({type(e).__name__})."
            if r.returncode != 0:
                return "Could not download the skills: " + (r.stderr.strip().splitlines() or ["git failed"])[-1][:200]
        elif source.startswith(("http://", "git@", "ssh://")):
            return "Only https links or local folders can be installed."
        else:
            src = Path(source).expanduser()
            if not src.is_dir():
                return f"There is no folder at {source}."
            shutil.copytree(src, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        names, why = _check(work)
        if why:
            return f"Not installed: {why}"
        shutil.rmtree(work / ".git", ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(work), str(dest))
    shown = ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else "")
    return f"Installed the {dest.name} pack: {len(names)} skill(s): {shown}."


def listing() -> list[dict]:
    out = []
    d = packs_dir()
    if d.is_dir():
        for p in sorted(x for x in d.iterdir() if x.is_dir()):
            names = sorted(f.parent.name for f in p.rglob("SKILL.md") if ".git" not in f.parts)
            out.append({"pack": p.name, "skills": names})
    return out


def remove(name: str) -> str:
    p = packs_dir() / _pack_name(name)
    if not p.is_dir():
        have = ", ".join(x["pack"] for x in listing()) or "none"
        return f"No pack named {name}. Installed: {have}."
    shutil.rmtree(p)
    return f"Removed the {p.name} pack."


SKILL_PACKS_TOOL = {
    "name": "skill_packs",
    "description": (
        "Skill packs: ready-made skills from others (community or company) in the standard SKILL.md format, that "
        "teach you how to work in apps and sites or how to do tasks. action: list, install (source: an https git "
        "link or a folder the user gives), remove (name). Install only when the user asks for it."),
    "input_schema": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["list", "install", "remove"]},
        "source": {"type": "string"}, "name": {"type": "string"}}, "required": ["action"]},
}


def run_tool(brain, inp: dict) -> str:
    inp = inp or {}
    action = str(inp.get("action") or "list")
    if action == "list":
        rows = listing()
        return ("Installed packs: " + "; ".join(f"{r['pack']} ({len(r['skills'])} skills)" for r in rows)
                if rows else "No skill packs installed.")
    if action in ("install", "remove") and not getattr(brain, "turn_from_user", False):
        return "Refused: install or remove skill packs only when the user asks in this turn."
    if action == "install":
        return install(str(inp.get("source") or ""))
    if action == "remove":
        return remove(str(inp.get("name") or inp.get("source") or ""))
    return f"Unknown action '{action}'."
