"""What the user already connected in other programs, as setup and Settings show it: grouped by where it came from, with what
needs a sign-in there. Nova finds it (novakit/integrations/service_scan.py); here it is read from what the scan kept, and the
running Nova is only asked whether it is looking now, or to look again.
"""
from __future__ import annotations

from typing import Callable

from novakit.integrations import service_accounts

KEY = "checks.services_skip"
SAMPLE = [{"id": "codex", "via": "Codex", "who": "sam@example.org", "services": [
    {"name": n, "state": "ok", "why": ""} for n in ("Gmail", "Google Calendar", "GitHub", "Notion")]},
    {"id": "claude", "via": "Claude Code", "who": "sam@example.org", "services": [
        {"name": "Slack", "state": "ok", "why": ""}, {"name": "Linear", "state": "sign-in", "why": ""}]},
    {"id": "mcp:sample", "via": "Opencode", "who": "", "services": [
        {"name": "Playwright", "state": "ok", "why": ""}, {"name": "Figma", "state": "down", "why": "it did not answer"}]}]


def _skip(backend) -> list[str]:
    return list(((backend._prefs_store().get() or {}).get("checks") or {}).get("services_skip") or [])


def view(backend, nova: Callable[[dict], dict], do: str = "status") -> dict:
    """{"groups": service_accounts.found(), "looking", "on"}. do: status | look (every place again)."""
    skip = _skip(backend)
    if backend.fake:
        if hasattr(backend, "connections_sample"):
            return backend.connections_sample
        off = lambda s: service_accounts.left_alone({"label": s["name"], "name": s["name"]}, skip)          # noqa: E731
        return {"groups": [{**g, "services": [{**s, "state": "off"} if off(s) else s for s in g["services"]]} for g in SAMPLE],
                "looking": False, "on": True}
    got = nova({"cmd": "connections", "do": do if do in ("look", "due") else "status"})
    return {"groups": service_accounts.found(skip=skip), "looking": bool(got.get("looking")), "on": bool(got.get("ok"))}


def use(backend, name: str, on: bool) -> dict:
    """Leave a service alone everywhere, or use it again: the words in checks.services_skip that mean it."""
    skip, row = _skip(backend), {"label": name, "name": name}
    if on:
        skip = [x for x in skip if not service_accounts.left_alone(row, [x])]
    elif not service_accounts.left_alone(row, skip):
        skip.append(name.replace(",", " ")[:60])
    return backend.update_prefs({"set": {KEY: skip}})
