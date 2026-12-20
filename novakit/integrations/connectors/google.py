"""Google (Gmail and Calendar) through the locally installed `gws` CLI (googleworkspace/cli 0.22.x).

Each account is one gws config folder, passed to gws through the env var GOOGLE_WORKSPACE_CLI_CONFIG_DIR.
Accounts are found on disk: ~/.config/gws is the account "default", and every ~/.config/gws-NAME folder is the
account NAME (for example ~/.config/gws-school is "school"). With no folder at all, "default" is still listed so
the status can say how to sign in.

Each account can also name a GCP quota project (GOOGLE_WORKSPACE_PROJECT_ID), needed when the OAuth client lives
in a project the account may not use. Add, rename or change accounts in ~/.config/voice-assistant/connectors.json:
  {"google": {"accounts": {"school": {"config_dir": "~/.config/gws-school", "quota_project": "..."}}}}
A name given there for a folder that was found replaces the found name.

Rules: read and draft freely; send_draft only after the user said yes out loud.
Every call has a timeout; bodies and lists are capped. Nothing here prints tokens.
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import datetime as dt
import email.utils
import functools
import html
import json
import logging
import os
import re
import shutil
import subprocess
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path

from ._common import Lookup, load_config, parse_iso, redact, short, to_epoch

log = logging.getLogger("nova.connectors.google")

GWS_TIMEOUT = 40          # seconds per gws call
MAX_LIST = 25             # most messages per new_mail call
MAX_EVENTS = 50
BODY_CAP = 8000           # characters of a mail body handed to the model
MAX_ATTENDEES = 15

CONFIG_ROOT = Path("~/.config")       # where gws keeps its config folders
DEFAULT_NAME = "default"              # the account in ~/.config/gws
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")

# Event types that are not real meetings.
_SKIP_EVENT_TYPES = {"workingLocation"}


class GwsError(Exception):
    """A gws call failed. The message is plain English and safe to show."""


# ---------------------------------------------------------------- accounts and running gws

def _discovered() -> dict:
    """The gws config folders on this Mac: ~/.config/gws and ~/.config/gws-NAME."""
    root = Path(os.path.expanduser(str(CONFIG_ROOT)))
    table = {}
    try:
        if (root / "gws").is_dir():
            table[DEFAULT_NAME] = {"config_dir": str(CONFIG_ROOT / "gws"), "quota_project": None}
        for d in sorted(root.glob("gws-*")):
            name = d.name[len("gws-"):].lower()
            if d.is_dir() and _NAME_RE.match(name) and name not in table:
                table[name] = {"config_dir": str(CONFIG_ROOT / d.name), "quota_project": None}
    except OSError:
        pass
    return table


def _same_dir(a: str, b: str) -> bool:
    return os.path.normpath(os.path.expanduser(a or "")) == os.path.normpath(os.path.expanduser(b or ""))


def _account_table() -> dict:
    table = _discovered()
    over = (load_config().get("google") or {}).get("accounts") or {}
    for name, cfg in over.items():
        if not isinstance(cfg, dict):
            continue
        if name not in table and cfg.get("config_dir"):
            found = next((n for n, c in table.items() if _same_dir(c.get("config_dir"), cfg["config_dir"])), None)
            if found:                                   # the user's own name for a found folder
                table[name] = table.pop(found)
        table.setdefault(name, {"quota_project": None}).update(cfg)
    if not table:
        table[DEFAULT_NAME] = {"config_dir": str(CONFIG_ROOT / "gws"), "quota_project": None}
    return table


def accounts() -> list[str]:
    return list(_account_table())


def _resolve(account: str) -> tuple[str, dict]:
    name = account[len("google_"):] if str(account).startswith("google_") else account
    table = _account_table()
    if name not in table:
        raise GwsError(f"I don't know a Google account called '{account}'. Known: {', '.join(table)}.")
    return name, table[name]


def _gws_path() -> str | None:
    found = shutil.which("gws")
    if found:
        return found
    # Nova may run under launchd with a short PATH.
    for cand in ("~/.local/bin/gws", "/opt/homebrew/bin/gws", "/usr/local/bin/gws"):
        p = Path(os.path.expanduser(cand))
        if p.exists():
            return str(p)
    return None


def _login_hint(name: str, cfg: dict) -> str:
    return (f"Run this in Terminal to sign in again: "
            f"GOOGLE_WORKSPACE_CLI_CONFIG_DIR={cfg['config_dir']} gws auth login")


def _explain(name: str, cfg: dict, text: str) -> str:
    """Turn gws / Google API error text into one friendly sentence."""
    t = text.lower()
    label = f"the {name} Google account"
    if "invalid_rapt" in t or "invalid_grant" in t or "reauth" in t or "token has been expired" in t:
        return f"Google sign-in for {label} has expired. {_login_hint(name, cfg)}"
    if "serviceusage" in t or "does not have required permission to use project" in t:
        return (f"{label.capitalize()} is not allowed to use its quota project. Set a project it owns as "
                f"google.accounts.{name}.quota_project in ~/.config/voice-assistant/connectors.json.")
    if "has not been used in project" in t or "is disabled" in t:
        return f"The needed Google API is turned off in the quota project for {label}. {short(text, 220)}"
    if "insufficient" in t and "scope" in t:
        return f"{label.capitalize()} was signed in without the needed permission. {_login_hint(name, cfg)}"
    if "no credentials" in t or "not logged in" in t or "credentials not found" in t:
        return f"{label.capitalize()} is not signed in yet. {_login_hint(name, cfg)}"
    return f"Google said: {short(redact(text), 240)}"


def _run(account: str, args: list[str], timeout: float = GWS_TIMEOUT) -> dict:
    """Run `gws <args>` for one account and return its JSON. Raises GwsError with a friendly message."""
    name, cfg = _resolve(account)
    exe = _gws_path()
    if not exe:
        raise GwsError("The gws command is not installed, so I can't reach Google. Install googleworkspace/cli.")
    env = dict(os.environ)
    env["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"] = os.path.expanduser(cfg["config_dir"])
    env.pop("GOOGLE_WORKSPACE_PROJECT_ID", None)  # each account uses only its own quota project
    if cfg.get("quota_project"):
        env["GOOGLE_WORKSPACE_PROJECT_ID"] = cfg["quota_project"]
    env.pop("GOOGLE_WORKSPACE_CLI_TOKEN", None)  # never let a stray token pick the wrong account
    try:
        p = subprocess.run([exe, *args], env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GwsError(f"Google took longer than {int(timeout)} seconds to answer for the {name} account.")
    except OSError as e:
        raise GwsError(f"I couldn't start gws: {redact(str(e))}")
    out = (p.stdout or "").strip()
    data = None
    if out:
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            start = out.find("{")
            if start >= 0:
                try:
                    data = json.loads(out[start:])
                except json.JSONDecodeError:
                    data = None
    if isinstance(data, dict) and "error" in data:
        err = data["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise GwsError(_explain(name, cfg, str(msg)))
    if p.returncode != 0:
        raise GwsError(_explain(name, cfg, (p.stderr or "") + " " + out))
    if data is None:
        if not out:
            return {}
        raise GwsError("gws returned something I couldn't read.")
    return data


def _params(**kw) -> list[str]:
    return ["--params", json.dumps(kw)]


# ---------------------------------------------------------------- mail

def _headers(payload: dict) -> dict:
    hs = {}
    for h in (payload or {}).get("headers") or []:
        name = h.get("name", "")
        if name and name not in hs:
            hs[name] = h.get("value", "")
    return hs


def _mail_meta(m: dict) -> dict:
    hs = _headers(m.get("payload") or {})
    labels = m.get("labelIds") or []
    date = hs.get("Date", "")
    try:
        if m.get("internalDate"):
            date = dt.datetime.fromtimestamp(int(m["internalDate"]) / 1000, dt.timezone.utc).isoformat()
    except (TypeError, ValueError):
        pass
    return {
        "id": m.get("id", ""),
        "thread_id": m.get("threadId", ""),
        "from": hs.get("From", ""),
        "to": hs.get("To", ""),
        "subject": hs.get("Subject", ""),
        "snippet": html.unescape(m.get("snippet", "")),
        "date": date,
        "unread": "UNREAD" in labels,
        "labels": labels,
    }


def new_mail(account: str, since_iso, limit: int = MAX_LIST, query: str = "",
             raise_errors: bool = False) -> list[dict]:
    """Mail that arrived since `since_iso` (not sent by me, no drafts or chats). Newest first.

    Returns [] when the account can't be reached (status() says why), unless raise_errors=True.
    """
    limit = max(1, min(int(limit), MAX_LIST))
    try:
        since = int(to_epoch(since_iso))
        q = f"after:{since} -in:sent -in:drafts -in:chats"
        if query:
            q += f" {query}"
        listing = _run(account, ["gmail", "users", "messages", "list",
                                 *_params(userId="me", maxResults=limit, q=q)])
    except (GwsError, ValueError) as e:
        log.warning("new_mail(%s) failed: %s", account, e)
        if raise_errors:
            raise GwsError(str(e)) from None
        return []
    ids = [m["id"] for m in (listing.get("messages") or [])[:limit] if m.get("id")]

    def fetch(mid):
        try:
            return _mail_meta(_run(account, ["gmail", "users", "messages", "get", *_params(
                userId="me", id=mid, format="metadata", metadataHeaders=["From", "To", "Subject", "Date"])]))
        except GwsError as e:
            log.warning("message metadata failed for one message: %s", e)
            return None

    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        items = [x for x in pool.map(fetch, ids) if x]
    out = []
    for it in items:
        try:
            if parse_iso(it["date"]).timestamp() < since:
                continue
        except ValueError:
            pass
        out.append(it)
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


class _TextFromHtml(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self._skip += 1
        elif tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(src: str) -> str:
    p = _TextFromHtml()
    try:
        p.feed(src)
        p.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", src)
    text = "".join(p.parts)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def _b64(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except Exception:
        return ""


def _walk_parts(payload: dict, found: dict, attachments: list):
    mime = payload.get("mimeType", "")
    body = payload.get("body") or {}
    fname = payload.get("filename")
    if fname:
        attachments.append({"filename": fname, "mime": mime, "size": body.get("size", 0)})
    elif mime == "text/plain" and body.get("data") and "plain" not in found:
        found["plain"] = _b64(body["data"])
    elif mime == "text/html" and body.get("data") and "html" not in found:
        found["html"] = _b64(body["data"])
    for part in payload.get("parts") or []:
        _walk_parts(part, found, attachments)


_QUOTE_CUTS = [
    re.compile(r"\n[^\n]{0,10}On [^\n]{0,300}(\n[^\n]{0,120})?wrote:\s*\n", re.I),
    re.compile(r"\n-{2,}\s*Original Message\s*-{2,}", re.I),
    re.compile(r"\n_{8,}\s*\n\s*From:", re.I),
    re.compile(r"\nFrom: [^\n]+\n(Sent|Date): [^\n]+\n", re.I),
    re.compile(r"\n-- \n"),                       # standard signature separator
    re.compile(r"\nSent from my (iPhone|iPad|Android|mobile)[^\n]*", re.I),
]


def clean_body(text: str, cap: int = BODY_CAP) -> str:
    """Strip quoted replies and signatures where easy, collapse blank lines, cap the length."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = "\n" + t
    cut = len(t)
    for rx in _QUOTE_CUTS:
        m = rx.search(t)
        if m and m.start() > 0 and m.start() < cut:
            cut = m.start()
    t = t[:cut]
    t = "\n".join(line for line in t.split("\n") if not line.lstrip().startswith(">"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if len(t) > cap:
        t = t[:cap].rstrip() + "\n[... cut, message is longer]"
    return t


def read_mail(account: str, id: str) -> dict:
    """Full text of one message (quotes and signature stripped, capped) plus its headers."""
    try:
        m = _run(account, ["gmail", "users", "messages", "get", *_params(userId="me", id=id, format="full")])
    except GwsError as e:
        return {"ok": False, "error": str(e), "id": id}
    payload = m.get("payload") or {}
    hs = _headers(payload)
    found: dict = {}
    attachments: list = []
    _walk_parts(payload, found, attachments)
    if "plain" in found and found["plain"].strip():
        raw = found["plain"]
    elif "html" in found:
        raw = html_to_text(found["html"])
    else:
        raw = html.unescape(m.get("snippet", ""))
    keep = ("From", "To", "Cc", "Reply-To", "Subject", "Date", "Message-ID", "Message-Id", "List-Unsubscribe")
    meta = _mail_meta(m)
    return {
        "ok": True,
        "id": m.get("id", id),
        "thread_id": m.get("threadId", ""),
        "headers": {k: v for k, v in hs.items() if k in keep},
        "from": meta["from"], "to": meta["to"], "subject": meta["subject"], "date": meta["date"],
        "labels": meta["labels"], "unread": meta["unread"],
        "body": clean_body(raw),
        "attachments": attachments[:20],
    }


def _raw_message(to: str, subject: str, body: str, extra_headers: dict | None = None) -> str:
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    for k, v in (extra_headers or {}).items():
        if v:
            msg[k] = v
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode().rstrip("=")


def create_draft(account: str, to: str, subject: str, body: str, in_reply_to: str | None = None) -> dict:
    """Create a Gmail draft. Never sends. `in_reply_to` is the Gmail message id being answered;
    the draft then joins that thread with the right In-Reply-To and References headers."""
    extra = {}
    thread_id = None
    try:
        if in_reply_to:
            orig = _run(account, ["gmail", "users", "messages", "get", *_params(
                userId="me", id=in_reply_to, format="metadata",
                metadataHeaders=["Message-ID", "Message-Id", "References", "Subject", "From", "Reply-To"])])
            hs = _headers(orig.get("payload") or {})
            mid = hs.get("Message-ID") or hs.get("Message-Id") or ""
            thread_id = orig.get("threadId")
            if mid:
                extra["In-Reply-To"] = mid
                extra["References"] = (hs.get("References", "") + " " + mid).strip()
            if not subject:
                s = hs.get("Subject", "")
                subject = s if s.lower().startswith("re:") else f"Re: {s}"
            if not to:
                to = hs.get("Reply-To") or hs.get("From", "")
        if not to:
            return {"ok": False, "error": "I need someone to send it to."}
        message = {"raw": _raw_message(to, subject, body, extra)}
        if thread_id:
            message["threadId"] = thread_id
        res = _run(account, ["gmail", "users", "drafts", "create", *_params(userId="me"),
                             "--json", json.dumps({"message": message})])
    except GwsError as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "account": _resolve(account)[0],
        "draft_id": res.get("id", ""),
        "message_id": (res.get("message") or {}).get("id", ""),
        "thread_id": (res.get("message") or {}).get("threadId", thread_id or ""),
        "to": to,
        "subject": subject,
    }


def send_draft(account: str, draft_id: str) -> dict:
    """Send an existing draft. Only call this after the user explicitly approved this exact draft."""
    if not draft_id:
        return {"ok": False, "error": "No draft id given."}
    try:
        res = _run(account, ["gmail", "users", "drafts", "send", *_params(userId="me"),
                             "--json", json.dumps({"id": draft_id})])
    except GwsError as e:
        return {"ok": False, "error": str(e)}
    log.info("draft sent on %s account", _resolve(account)[0])
    return {"ok": True, "message_id": res.get("id", ""), "thread_id": res.get("threadId", ""),
            "labels": res.get("labelIds", [])}


# ---------------------------------------------------------------- looking things up

def search_mail(account: str, words: str, limit: int = 4) -> list[dict]:
    """The newest mail that a Gmail search finds, with its text. Raises GwsError."""
    listing = _run(account, ["gmail", "users", "messages", "list",
                             *_params(userId="me", maxResults=limit, q=f"({words}) -in:drafts -in:spam -in:trash")])
    ids = [m["id"] for m in (listing.get("messages") or [])[:limit] if m.get("id")]
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        mails = [m for m in pool.map(lambda i: read_mail(account, i), ids) if m["ok"]]
    return [{"id": m["id"], "title": m["subject"], "who": f"{m['from']} to {m['to']}", "when": m["date"], "text": m["body"],
             "link": f"https://mail.google.com/mail/#all/{m['thread_id']}"} for m in mails]


def search_files(account: str, words: str, limit: int = 5) -> list[dict]:
    """Files in Google Drive whose name or text has the words: what they are called, not what they say. Raises GwsError."""
    quoted = words.replace("\\", "\\\\").replace("'", "\\'")
    found = _run(account, ["drive", "files", "list", *_params(
        q=f"fullText contains '{quoted}' and trashed = false", pageSize=limit,
        fields="files(id,name,modifiedTime,webViewLink,description,lastModifyingUser(displayName))")])
    return [{"id": f.get("id", ""), "title": f.get("name", ""), "who": (f.get("lastModifyingUser") or {}).get("displayName", ""),
             "when": f.get("modifiedTime", ""), "text": f.get("description", ""), "link": f.get("webViewLink", "")}
            for f in found.get("files") or []]


@functools.lru_cache(maxsize=16)
def _reads_files(account: str) -> bool:
    """Did the user let this account's files be read? Raises GwsError."""
    return any("/auth/drive" in s for s in _run(account, ["auth", "status"], timeout=20).get("scopes") or [])


def lookups() -> list[Lookup]:
    out = []
    for a in accounts():
        out.append(Lookup("mail", f"Gmail ({a})", "the person's mail. Words as in a Gmail search: names, subject words, newer_than:60d",
                          functools.partial(search_mail, a)))
        try:
            if _reads_files(a):
                out.append(Lookup("files", f"Google Drive ({a})", "the person's documents, by words in their name or text: only their "
                                  "titles and links come back", functools.partial(search_files, a)))
        except GwsError as e:
            log.warning("no file search for %s: %s", a, e)
    return out


# ---------------------------------------------------------------- calendar

def _event(ev: dict) -> dict:
    start = ev.get("start") or {}
    end = ev.get("end") or {}
    link = ev.get("hangoutLink") or ""
    if not link:
        for ep in ((ev.get("conferenceData") or {}).get("entryPoints") or []):
            if ep.get("entryPointType") == "video" and ep.get("uri"):
                link = ep["uri"]
                break
    attendees, my_response = [], None
    for a in ev.get("attendees") or []:
        if a.get("self"):
            my_response = a.get("responseStatus")
        if a.get("resource"):
            continue
        attendees.append(a.get("displayName") or a.get("email", ""))
    extra = len(attendees) - MAX_ATTENDEES
    attendees = attendees[:MAX_ATTENDEES] + ([f"and {extra} more"] if extra > 0 else [])
    return {
        "id": ev.get("id", ""),
        "series": ev.get("recurringEventId", ""),
        "about": (ev.get("description") or "")[:2000],
        "title": ev.get("summary") or "(no title)",
        "start": start.get("dateTime") or start.get("date", ""),
        "end": end.get("dateTime") or end.get("date", ""),
        "all_day": "date" in start and "dateTime" not in start,
        "location": ev.get("location", ""),
        "attendees": attendees,
        "link": link,
        "html_link": ev.get("htmlLink", ""),
        "my_response": my_response,
        "type": ev.get("eventType", "default"),
    }


def events(account: str, start_iso, end_iso, limit: int = MAX_EVENTS,
           raise_errors: bool = False) -> list[dict]:
    """Events on the primary calendar between two times, in start order. Skips cancelled
    events and working-location markers. Returns [] when the account can't be reached."""
    try:
        res = _run(account, ["calendar", "events", "list", *_params(
            calendarId="primary",
            timeMin=parse_iso(start_iso).isoformat(),
            timeMax=parse_iso(end_iso).isoformat(),
            singleEvents=True, orderBy="startTime",
            maxResults=max(1, min(int(limit), MAX_EVENTS)))])
    except (GwsError, ValueError) as e:
        log.warning("events(%s) failed: %s", account, e)
        if raise_errors:
            raise GwsError(str(e)) from None
        return []
    out = []
    for ev in res.get("items") or []:
        if ev.get("status") == "cancelled" or ev.get("eventType") in _SKIP_EVENT_TYPES:
            continue
        out.append(_event(ev))
    return out


# ---------------------------------------------------------------- status

def configured() -> bool:
    """Cheap and local, no network and no gws call: gws is installed and at least one account folder exists.
    The proactive engine reads nothing from Google (and reports no problem about it) when this is False."""
    if not _gws_path():
        return False
    try:
        return any(Path(os.path.expanduser(cfg.get("config_dir") or "")).is_dir()
                   for cfg in _account_table().values() if cfg.get("config_dir"))
    except Exception:
        return False


def account_status(account: str, deep: bool = True) -> str:
    """'ok' or a plain-English problem. deep=True also makes one tiny read call (Gmail profile)
    to catch quota-project and API problems that the local auth check can't see."""
    try:
        name, cfg = _resolve(account)
    except GwsError as e:
        return str(e)
    if not Path(os.path.expanduser(cfg["config_dir"])).is_dir():
        return f"The {name} Google account is not set up on this Mac. {_login_hint(name, cfg)}"
    try:
        st = _run(account, ["auth", "status"], timeout=20)
    except GwsError as e:
        return str(e)
    if st.get("token_valid") is False or st.get("token_error"):
        return f"Google sign-in for the {name} account has expired. {_login_hint(name, cfg)}"
    if not st.get("has_refresh_token", True):
        return f"The {name} Google account is not signed in. {_login_hint(name, cfg)}"
    scopes = " ".join(st.get("scopes") or [])
    if scopes and ("gmail" not in scopes or "calendar" not in scopes):
        return f"The {name} Google account is missing Gmail or Calendar permission. {_login_hint(name, cfg)}"
    if deep:
        try:
            _run(account, ["gmail", "users", "getProfile", *_params(userId="me")], timeout=20)
        except GwsError as e:
            return str(e)
    return "ok"


def status(deep: bool = True) -> dict:
    names = accounts()
    with cf.ThreadPoolExecutor(max_workers=len(names) or 1) as pool:
        results = list(pool.map(lambda n: account_status(n, deep), names))
    return dict(zip(names, results))


def signed_in_emails() -> list[str]:
    """Email addresses of the signed-in Google accounts (used to find the user in Notion)."""
    out = []
    for n in accounts():
        try:
            u = _run(n, ["auth", "status"], timeout=20).get("user")
        except GwsError:
            continue
        if u and "@" in u:
            out.append(email.utils.parseaddr(u)[1].lower() or u.lower())
    return out
