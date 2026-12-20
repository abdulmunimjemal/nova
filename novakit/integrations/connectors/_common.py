"""Small helpers shared by the connectors: time parsing, config, token files, HTTP.

Nothing here ever logs or returns a token.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger("nova.connectors")

CONFIG_DIR = Path(os.path.expanduser("~/.config/voice-assistant"))
KEYS_DIR = CONFIG_DIR / "keys"
# Optional overrides for the connectors (quota projects, Notion user emails, limits).
CONFIG_FILE = CONFIG_DIR / "connectors.json"

USER_AGENT = "Nova-assistant/1.0"
HTTP_TIMEOUT = 15

_SECRET_RE = re.compile(
    r"(ya29\.[\w\-.]+|1//[\w\-]+|xox[abpre]-[\w\-]+|secret_[\w]+|ntn_[\w]+|Bearer\s+\S+)"
)

# For the model, when nothing is connected for what it wants.
ON_SCREEN = ("That says nothing about what they have. Do it in the app or page where they have it instead: if it is on the screen now, "
             "go on there with what you see, else open it.")


class Lookup(NamedTuple):
    """A place of the user's that can be searched, read only. Several may share a name: two mail accounts."""
    name: str
    label: str                                   # for the user
    about: str                                   # for the model: what is there, and how to write the words
    find: Callable[[str], list[dict]]            # words -> [{id, title, who, when, text, link}]; raises when it cannot be read


def redact(text: str) -> str:
    """Remove anything that looks like a token from a message before it is shown or logged."""
    return _SECRET_RE.sub("<hidden>", text or "")


def load_config() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text())
    except FileNotFoundError:
        return {}
    except Exception as e:  # bad JSON should not break the assistant
        log.warning("connectors.json could not be read: %s", e)
        return {}


def read_token(name: str) -> str | None:
    """Token from ~/.config/voice-assistant/keys/<name>, or None if missing or empty."""
    try:
        tok = (KEYS_DIR / name).read_text().strip()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return None
    return tok or None


def parse_iso(value: str | dt.datetime | None) -> dt.datetime:
    """Parse an ISO time into an aware datetime. Naive times are taken as local time."""
    if value is None:
        return dt.datetime.now(dt.timezone.utc)
    if isinstance(value, dt.datetime):
        d = value
    else:
        s = str(value).strip()
        if len(s) == 10:  # plain date
            s += "T00:00:00"
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.astimezone()  # local zone
    return d


def to_epoch(value) -> float:
    return parse_iso(value).timestamp()


def iso_from_epoch(seconds: float) -> str:
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat()


def short(text: str, limit: int = 200) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= limit else t[: limit - 3].rstrip() + "..."


class HttpError(Exception):
    def __init__(self, status: int, message: str, retry_after: float | None = None):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.retry_after = retry_after


def http_json(method: str, url: str, headers: dict | None = None, body: dict | None = None,
              timeout: float = HTTP_TIMEOUT) -> dict:
    """Plain urllib JSON request. Raises HttpError with a redacted message on failure."""
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json; charset=utf-8")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(5_000_000)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read(20_000).decode("utf-8", "replace")
            j = json.loads(detail)
            detail = j.get("message") or j.get("error") or detail
        except Exception:
            detail = str(e.reason)
        ra = e.headers.get("Retry-After") if e.headers else None
        raise HttpError(e.code, redact(str(detail))[:300], float(ra) if ra and ra.isdigit() else None)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HttpError(0, redact(str(getattr(e, "reason", e)))[:300])
    try:
        return json.loads(raw.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError:
        raise HttpError(0, "the service returned something that is not JSON")
