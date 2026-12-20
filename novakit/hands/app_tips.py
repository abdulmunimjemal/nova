"""How to work fast in a given app or site, as plugins: skills in the agentskills.io SKILL.md format (the same format
Claude Code, Hermes and community skill repositories use) whose front matter says which apps or sites they cover:

    ---
    name: my-app
    description: Work fast in My App
    metadata:
      apps: [my app]
      sites: [example.com/my-app]
    ---
    body: the know-how the model reads

Nova ships with none: it works an app out from what it sees. Where they come from, later ones winning for the same name:
  1. installed packs: DATA/skills/.packs/<pack>/**/SKILL.md (novakit/brain/memory/packs.py installs them)
  2. the user's own Nova skills with apps or sites in their metadata: DATA/skills/<name>/SKILL.md

A skill may also list quick named actions in a fenced block the router (novakit/brain/decide/router.py) can
run without the model ("*" in apps means every app):

    ```actions
    - name: mute
      when: turn the microphone on or off
      steps: [{do: key, keys: cmd+d}]
    - name: menu
      when: run any menu command by its name
      text: true
      steps: [{do: key, keys: "option+/"}, {do: wait, ms: 500}, {do: type, text: "{text}"}, {do: key, keys: return}]
    ```

The matching skill is added to the first screen-tool result for that app or site in an exchange
(novakit/hands/screen_run.py), next to the user's own app notes."""
from __future__ import annotations

import re
import threading
from pathlib import Path

import yaml

from novakit.brain.memory.memory import threat_reason
from novakit.brain.memory.skills import split_front_matter
from novakit.core import paths

MAX_TIP_CHARS = 3500

_lock = threading.Lock()
_cache: dict = {"key": None, "skills": []}


def _skill_files() -> list[Path]:
    files: list[Path] = []
    data = paths.data_dir() / "skills"
    packs = data / ".packs"
    if packs.is_dir():
        files += sorted(p for p in packs.rglob("SKILL.md") if ".git" not in p.parts)
    if data.is_dir():
        files += sorted(data.glob("*/SKILL.md"))
    return files


def _as_list(v) -> list[str]:
    if isinstance(v, str):
        v = [v]
    return [str(x).strip().lower() for x in (v or []) if str(x).strip()]


def _parse(path: Path) -> dict | None:
    try:
        fm, body = split_front_matter(path.read_text(encoding="utf-8-sig"))
    except OSError:
        return None
    meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
    nova = meta.get("nova") if isinstance(meta.get("nova"), dict) else {}
    apps = _as_list(meta.get("apps") or nova.get("apps") or fm.get("apps"))
    sites = _as_list(meta.get("sites") or nova.get("sites") or fm.get("sites"))
    if not (apps or sites) or not body.strip() or threat_reason(body):     # rescanned on every read
        return None
    actions, body = _actions(body)
    return {"name": str(fm.get("name") or path.parent.name), "apps": apps, "sites": sites, "actions": actions,
            "body": body.strip()[:MAX_TIP_CHARS], "path": str(path)}


_ACTIONS_BLOCK = re.compile(r"```actions\s*\n(.*?)\n```", re.S)


def _actions(body: str) -> tuple[list[dict], str]:
    """(named actions, body without the block). Bad entries are skipped."""
    out: list[dict] = []
    for block in _ACTIONS_BLOCK.findall(body):
        try:
            rows = yaml.safe_load(block) or []
        except yaml.YAMLError:
            continue
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict) or not r.get("name") or not isinstance(r.get("steps"), list):
                continue
            steps = [s for s in r["steps"] if isinstance(s, dict) and s.get("do")]
            if steps:
                out.append({"name": str(r["name"]).strip().lower(), "when": str(r.get("when") or "").strip(),
                            "takes_text": bool(r.get("text")), "steps": steps})
    return out, _ACTIONS_BLOCK.sub("", body)


def skills() -> list[dict]:
    """Every app or site skill, read again only when a file changed."""
    files = _skill_files()
    key = tuple((str(f), f.stat().st_mtime_ns) for f in files if f.exists())
    with _lock:
        if _cache["key"] == key:
            return _cache["skills"]
        by_name: dict[str, dict] = {}
        for f in files:
            s = _parse(f)
            if s:
                by_name[s["name"]] = s          # later sources win: the user's over packs
        _cache.update(key=key, skills=list(by_name.values()))
        return _cache["skills"]


def tip_for(app: str) -> str | None:
    """The know-how for an app name, or None."""
    a = (app or "").strip().lower()
    if not a:
        return None
    for s in skills():
        if a in s["apps"] and "*" not in s["apps"]:
            return f"How to work fast in {app} (skill {s['name']}):\n{s['body']}"
    return None


def site_tip_for(text: str) -> tuple[str, str] | None:
    """(site, know-how) for a site named in a view or tool result (its address), or None."""
    head = str(text or "")[:3000].lower()
    for s in skills():
        for site in s["sites"]:
            if site in head:
                return site, f"How to work fast on {site} (skill {s['name']}):\n{s['body']}"
    return None


def actions_for(app: str, where: str = "") -> list[dict]:
    """The named actions for the front app (and the site in `where`, its address or view), plus the ones for every
    app; an app's own action wins over a general one of the same name."""
    a = (app or "").strip().lower()
    head = str(where or "")[:3000].lower()
    general: dict[str, dict] = {}
    own: dict[str, dict] = {}
    for s in skills():
        if "*" in s["apps"]:
            general.update({x["name"]: x for x in s["actions"]})
        elif (a and a in s["apps"]) or any(site in head for site in s["sites"]):
            own.update({x["name"]: x for x in s["actions"]})
    return list({**general, **own}.values())


def covered() -> dict:
    """{"apps": [...], "sites": [...]} that have know-how, for the prompt and the settings page."""
    apps, sites = set(), set()
    for s in skills():
        apps.update(s["apps"])
        sites.update(s["sites"])
    return {"apps": sorted(apps), "sites": sorted(sites)}
