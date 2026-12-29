"""Slack, read-only: direct messages and @mentions since a time.

Token: a Slack *user* token (starts with xoxp-) in ~/.config/voice-assistant/keys/slack.
User token scopes needed:
  search:read                  find @mentions of you in channels (search.messages)
  im:read, im:history          list and read your direct messages
  mpim:read, mpim:history      list and read your group direct messages
  users:read                   show people's names instead of ids
Nothing here posts, reacts or marks anything as read.
"""
from __future__ import annotations

import datetime as dt
import logging
import urllib.parse

from ._common import HttpError, Lookup, http_json, iso_from_epoch, load_config, read_token, short, to_epoch

log = logging.getLogger("nova.connectors.slack")

API = "https://slack.com/api/"
MAX_DM_CHANNELS = 25      # DM conversations scanned per digest (keeps us under Slack rate limits)
MAX_PER_CHANNEL = 15
MAX_MENTIONS = 30
MAX_ITEMS = 40
NEEDED_SCOPES = ["search:read", "im:read", "im:history", "mpim:read", "mpim:history", "users:read"]

SETUP_STEPS = (
    "Slack is not connected yet. To connect it:\n"
    "1. Open https://api.slack.com/apps and click Create New App, then From scratch. "
    "Name it Nova and pick your workspace.\n"
    "2. Open OAuth & Permissions. Under User Token Scopes (not Bot Token Scopes) add: "
    + ", ".join(NEEDED_SCOPES) + ".\n"
    "3. Click Install to Workspace and allow it. If your workspace needs admin approval, ask the admin.\n"
    "4. Copy the User OAuth Token (it starts with xoxp-).\n"
    "5. Save it on one line in ~/.config/voice-assistant/keys/slack, then run: "
    "chmod 600 ~/.config/voice-assistant/keys/slack"
)


class SlackError(Exception):
    def __init__(self, message: str, slow_down: bool = False):
        super().__init__(message)
        self.slow_down = slow_down               # Slack's rate limit: further calls now fail too


def _call(token: str, method: str, **params) -> dict:
    qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = API + method + (("?" + qs) if qs else "")
    try:
        res = http_json("GET", url, headers={"Authorization": f"Bearer {token}"})
    except HttpError as e:
        if e.status == 429:
            raise SlackError("Slack asked me to slow down; I'll try again on the next check.", slow_down=True)
        raise SlackError(f"Couldn't reach Slack ({e.message}).")
    if not res.get("ok"):
        err = res.get("error", "unknown_error")
        if err in ("invalid_auth", "not_authed", "token_revoked", "account_inactive", "token_expired"):
            raise SlackError("The Slack token no longer works. Create a new one.\n" + SETUP_STEPS)
        if err == "missing_scope":
            needed = res.get("needed", "")
            raise SlackError(f"The Slack token is missing the {needed or 'needed'} permission. "
                             f"Add it under User Token Scopes and reinstall the app.")
        if err == "not_allowed_token_type":
            raise SlackError("That Slack token is a bot token. Nova needs the User OAuth Token (xoxp-).")
        raise SlackError(f"Slack said: {err}")
    return res


def configured() -> bool:
    """Cheap and local: a Slack token is saved."""
    return bool(read_token("slack"))


def status() -> str:
    token = read_token("slack")
    if not token:
        return SETUP_STEPS
    if not token.startswith("xoxp-"):
        return ("The saved Slack token is not a user token. Nova needs the User OAuth Token, "
                "which starts with xoxp-.\n" + SETUP_STEPS)
    try:
        _call(token, "auth.test")
    except SlackError as e:
        return str(e)
    return "ok"


def _channel(ch: dict) -> str:
    return f"#{ch['name']}" if ch.get("name") and not ch.get("is_im") else "DM"


class _Names:
    def __init__(self, token: str, cap: int = 30):
        self.token, self.cap, self.cache = token, cap, {}

    def __call__(self, uid: str) -> str:
        if not uid:
            return "someone"
        if uid in self.cache:
            return self.cache[uid]
        name = uid
        if len(self.cache) < self.cap:
            try:
                u = _call(self.token, "users.info", user=uid).get("user") or {}
                p = u.get("profile") or {}
                name = p.get("display_name") or p.get("real_name") or u.get("real_name") or u.get("name") or uid
            except SlackError:
                pass
        self.cache[uid] = name
        return name


def search(words: str, limit: int = 8) -> list[dict]:
    """The newest messages with the words that the user can see. Raises SlackError."""
    res = _call(read_token("slack") or "", "search.messages", query=words, sort="timestamp", sort_dir="desc", count=limit)
    out = []
    for m in ((res.get("messages") or {}).get("matches") or [])[:limit]:
        ch = m.get("channel") or {}
        out.append({"id": f"{ch.get('id', '')}:{m.get('ts', '')}",
                    "title": _channel(ch),
                    "who": m.get("username") or "", "when": iso_from_epoch(m.get("ts", "")), "text": m.get("text", ""),
                    "link": m.get("permalink", "")})
    return out


def lookups() -> list[Lookup]:
    return [Lookup("slack", "Slack", "messages in channels and direct messages. Words as in a Slack search, for example from:maya", search)]


def digest_since(since_iso) -> list[dict]:
    """DMs and @mentions newer than `since_iso`, newest first. [] when Slack is not set up."""
    token = read_token("slack")
    if not token:
        return []
    since = to_epoch(since_iso)
    try:
        me = _call(token, "auth.test")
    except SlackError as e:
        log.warning("slack digest skipped: %s", e)
        return []
    my_id, team = me.get("user_id", ""), me.get("team", "")
    names = _Names(token)
    items: dict[str, dict] = {}

    # 1) mentions anywhere, through search (search dates are whole days, so filter by ts after)
    try:
        day = (dt.datetime.fromtimestamp(since, dt.timezone.utc) - dt.timedelta(days=1)).date().isoformat()
        res = _call(token, "search.messages", query=f"<@{my_id}> after:{day}", sort="timestamp",
                    sort_dir="desc", count=MAX_MENTIONS)
        for m in ((res.get("messages") or {}).get("matches") or [])[:MAX_MENTIONS]:
            ts = m.get("ts", "0")
            if float(ts) <= since or m.get("user") == my_id:
                continue
            ch = m.get("channel") or {}
            key = f"{ch.get('id', '')}:{ts}"
            items[key] = {
                "source": "slack", "account": team, "id": key, "kind": "mention",
                "channel": _channel(ch),
                "from": m.get("username") or names(m.get("user", "")),
                "text": short(m.get("text", ""), 300), "ts": iso_from_epoch(ts), "link": m.get("permalink", ""),
            }
    except SlackError as e:
        log.warning("slack mentions failed: %s", e)

    # 2) direct and group-direct messages
    try:
        convs = _call(token, "conversations.list", types="im,mpim", exclude_archived="true",
                      limit=200).get("channels") or []
        convs.sort(key=lambda c: c.get("updated") or c.get("created") or 0, reverse=True)
        most = int((load_config().get("slack") or {}).get("max_dm_channels", MAX_DM_CHANNELS))
        for c in convs[:most]:
            try:
                hist = _call(token, "conversations.history", channel=c["id"], oldest=f"{since:.6f}",
                             limit=MAX_PER_CHANNEL)
            except SlackError as e:
                log.warning("slack history failed for one DM: %s", e)
                if e.slow_down:
                    break
                continue
            for m in hist.get("messages") or []:
                ts = m.get("ts", "0")
                if float(ts) <= since or m.get("user") == my_id or m.get("subtype") in (
                        "channel_join", "channel_leave", "bot_add"):
                    continue
                key = f"{c['id']}:{ts}"
                label = "DM" if c.get("is_im") else "group DM"
                items[key] = {
                    "source": "slack", "account": team, "id": key, "kind": "dm",
                    "channel": label, "from": m.get("username") or names(m.get("user", "")),
                    "text": short(m.get("text", ""), 300), "ts": iso_from_epoch(ts), "link": "",
                }
    except SlackError as e:
        log.warning("slack DMs failed: %s", e)

    out = sorted(items.values(), key=lambda x: x["ts"], reverse=True)
    return out[:MAX_ITEMS]
