"""Notion, read-only: pages and database items assigned to you, mentioning you, or changed recently.

Token: a Notion internal integration secret (starts with ntn_ or secret_) in
~/.config/voice-assistant/keys/notion. The integration only sees pages that were shared with it.

Who "you" are in Notion: the person user whose email is in connectors.json
  {"notion": {"user_emails": ["you@example.com"]}}
or, if that is not set, whose email matches one of the signed-in Google accounts.
Nothing here edits, comments or deletes.
"""
from __future__ import annotations

import logging

from ._common import HttpError, Lookup, http_json, load_config, parse_iso, read_token, short, to_epoch
from novakit.integrations.connectors import google

log = logging.getLogger("nova.connectors.notion")

API = "https://api.notion.com/v1/"
NOTION_VERSION = "2022-06-28"
MAX_PAGES_SCANNED = 100     # recently edited pages looked at per digest
MAX_BODY_SCANS = 10         # pages whose first blocks are checked for @mentions
MAX_ITEMS = 30
MAX_CHANGED = 10            # plain "recently changed" pages kept (assigned and mentions always kept)

SETUP_STEPS = (
    "Notion is not connected yet. To connect it:\n"
    "1. Open https://www.notion.so/profile/integrations and click New integration.\n"
    "2. Name it Nova, pick your workspace, keep the type Internal, and save.\n"
    "3. Under Capabilities turn on Read content and Read user information including email addresses. "
    "Leave Update content and Insert content off. Save.\n"
    "4. Copy the Internal Integration Secret (it starts with ntn_).\n"
    "5. Save it on one line in ~/.config/voice-assistant/keys/notion, then run: "
    "chmod 600 ~/.config/voice-assistant/keys/notion\n"
    "6. In Notion, open each top-level page or database you want Nova to watch, click the ... menu, "
    "choose Connections, and add Nova. Pages inside it are included automatically."
)


class NotionError(Exception):
    pass


def _call(token: str, method: str, path: str, body: dict | None = None) -> dict:
    try:
        return http_json(method, API + path, body=body, headers={
            "Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION})
    except HttpError as e:
        if e.status == 401:
            raise NotionError("The Notion token no longer works. Create a new one.\n" + SETUP_STEPS)
        if e.status == 403:
            raise NotionError("The Nova integration is missing a capability. Turn on Read content and "
                              "Read user information including email addresses in its settings.")
        if e.status == 429:
            raise NotionError("Notion asked me to slow down; I'll try again on the next check.")
        raise NotionError(f"Couldn't reach Notion ({e.message}).")


def configured() -> bool:
    """Cheap and local: a Notion token is saved."""
    return bool(read_token("notion"))


def status() -> str:
    token = read_token("notion")
    if not token:
        return SETUP_STEPS
    try:
        _call(token, "GET", "users/me")
        res = _call(token, "POST", "search", {"page_size": 1})
    except NotionError as e:
        return str(e)
    if not res.get("results"):
        return ("Notion is connected, but no pages are shared with Nova yet. In Notion, open a page, "
                "click the ... menu, choose Connections, and add Nova.")
    if not _my_ids(token):
        return ("Notion is connected, but I can't tell which Notion user is you. Add your Notion email to "
                "~/.config/voice-assistant/connectors.json as {\"notion\": {\"user_emails\": [\"you@...\"]}}.")
    return "ok"


def _wanted_emails() -> list[str]:
    cfg = (load_config().get("notion") or {}).get("user_emails") or []
    if cfg:
        return [e.lower() for e in cfg]
    try:
        return google.signed_in_emails()
    except Exception:
        return []


def _my_ids(token: str) -> set[str]:
    """Notion user ids of the person, matched by email. Empty set if unknown."""
    cfg_ids = (load_config().get("notion") or {}).get("user_ids") or []
    if cfg_ids:
        return set(cfg_ids)
    emails = set(_wanted_emails())
    ids, cursor = set(), None
    for _ in range(5):  # at most 500 users
        try:
            path = "users?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            res = _call(token, "GET", path)
        except NotionError as e:
            log.warning("notion users failed: %s", e)
            break
        people = [u for u in res.get("results") or [] if u.get("type") == "person"]
        for u in people:
            mail = ((u.get("person") or {}).get("email") or "").lower()
            if mail and mail in emails:
                ids.add(u["id"])
        if not res.get("has_more"):
            # a one-person workspace: that person is the user
            if not ids and len(people) == 1 and cursor is None:
                ids.add(people[0]["id"])
            break
        cursor = res.get("next_cursor")
    return ids


def _plain(rich: list) -> str:
    return "".join((r or {}).get("plain_text", "") for r in rich or [])


def _title(page: dict) -> str:
    for prop in (page.get("properties") or {}).values():
        if prop.get("type") == "title":
            return _plain(prop.get("title")) or "(untitled)"
    return "(untitled)"


def _mentions_in(rich: list, ids: set[str]) -> bool:
    for r in rich or []:
        if r.get("type") == "mention":
            u = (r.get("mention") or {}).get("user") or {}
            if u.get("id") in ids:
                return True
    return False


def _classify(page: dict, ids: set[str]) -> tuple[str | None, dict]:
    """('assigned' | 'mentioned' | None, small summary of useful properties)."""
    reason, info = None, {}
    for name, prop in (page.get("properties") or {}).items():
        t = prop.get("type")
        if t == "people":
            if any(p.get("id") in ids for p in prop.get("people") or []):
                reason = "assigned"
        elif t in ("rich_text", "title"):
            if reason is None and _mentions_in(prop.get(t), ids):
                reason = "mentioned"
        elif t == "status" and prop.get("status"):
            info["status"] = prop["status"].get("name", "")
        elif t == "select" and prop.get("select") and name.lower() in ("status", "priority", "stage"):
            info[name.lower()] = prop["select"].get("name", "")
        elif t == "date" and prop.get("date") and ("due" in name.lower() or "deadline" in name.lower()):
            info["due"] = prop["date"].get("start", "")
    return reason, info


def _body_mentions(token: str, page_id: str, ids: set[str]) -> bool:
    try:
        res = _call(token, "GET", f"blocks/{page_id}/children?page_size=100")
    except NotionError:
        return False
    for b in res.get("results") or []:
        content = b.get(b.get("type", ""), {}) or {}
        if _mentions_in(content.get("rich_text"), ids):
            return True
    return False


def search(words: str, limit: int = 3) -> list[dict]:
    """The pages Notion finds for the words, with the beginning of their text. Raises NotionError."""
    token = read_token("notion") or ""
    found = _call(token, "POST", "search", {"query": words, "page_size": limit, "filter": {"property": "object", "value": "page"}})
    out = []
    for p in (found.get("results") or [])[:limit]:
        blocks = _call(token, "GET", f"blocks/{p['id']}/children?page_size=60").get("results") or []
        text = "\n".join(_plain((b.get(b.get("type", "")) or {}).get("rich_text") or []) for b in blocks)
        out.append({"id": p["id"], "title": _title(p), "who": "", "when": p.get("last_edited_time", ""), "text": text,
                    "link": p.get("url", "")})
    return out


def lookups() -> list[Lookup]:
    return [Lookup("notion", "Notion", "pages shared with Nova. Words from the page's title", search)]


def digest_since(since_iso) -> list[dict]:
    """Notion items changed after `since_iso`: assigned to you, mentioning you, then a few other
    recently changed pages. [] when Notion is not set up."""
    token = read_token("notion")
    if not token:
        return []
    since = to_epoch(since_iso)
    ids = _my_ids(token)
    pages, cursor = [], None
    try:
        while len(pages) < MAX_PAGES_SCANNED:
            body = {"filter": {"property": "object", "value": "page"},
                    "sort": {"direction": "descending", "timestamp": "last_edited_time"},
                    "page_size": 50}
            if cursor:
                body["start_cursor"] = cursor
            res = _call(token, "POST", "search", body)
            batch = res.get("results") or []
            stop = False
            for p in batch:
                if parse_iso(p.get("last_edited_time", "1970-01-01T00:00:00Z")).timestamp() <= since:
                    stop = True
                    break
                pages.append(p)
            if stop or not res.get("has_more"):
                break
            cursor = res.get("next_cursor")
    except NotionError as e:
        log.warning("notion digest failed: %s", e)
        return []

    items, changed, body_scans = [], [], 0
    for p in pages[:MAX_PAGES_SCANNED]:
        if p.get("archived") or p.get("in_trash"):
            continue
        reason, info = _classify(p, ids) if ids else (None, {})
        editor = (p.get("last_edited_by") or {}).get("id")
        if reason is None and ids and editor not in ids and body_scans < MAX_BODY_SCANS:
            body_scans += 1
            if _body_mentions(token, p["id"], ids):
                reason = "mentioned"
        parent = p.get("parent") or {}
        item = {
            "source": "notion", "account": "notion", "id": p.get("id", ""),
            "kind": reason or "changed",
            "title": short(_title(p), 150),
            "in_database": parent.get("type") == "database_id",
            "edited": p.get("last_edited_time", ""),
            "edited_by_me": bool(ids) and editor in ids,
            "link": p.get("url", ""),
            **info,
        }
        bits = [item["title"]] + [f"{k}: {v}" for k, v in info.items() if v]
        item["text"] = short(" | ".join(bits), 240)
        if reason:
            items.append(item)
        elif not item["edited_by_me"]:
            changed.append(item)
    return (items + changed[:MAX_CHANGED])[:MAX_ITEMS]
