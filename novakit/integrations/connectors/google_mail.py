"""Gmail and Drive through gws: new mail, reading a message in plain text, drafts, sending, and searches."""
from __future__ import annotations

import base64
import concurrent.futures as cf
import html
import json
import mimetypes
import os
import re
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from ._common import iso_from_epoch, parse_iso, to_epoch
from novakit.integrations.connectors import google_gws as gws
from novakit.integrations.connectors.google_gws import BODY_CAP, GwsError, MAX_LIST, json_params, log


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
    try:
        date = iso_from_epoch(int(m["internalDate"]) / 1000)
    except (KeyError, TypeError, ValueError):
        date = ""
    return {
        "id": m.get("id", ""),
        "thread_id": m.get("threadId", ""),
        "from": hs.get("From", ""),
        "to": hs.get("To", ""),
        "subject": hs.get("Subject", ""),
        "snippet": html.unescape(m.get("snippet", "")),
        "date": date or hs.get("Date", ""),
        "unread": "UNREAD" in labels,
        "labels": labels,
    }


def new_mail(account: str, since_iso, limit: int = MAX_LIST, query: str = "") -> list[dict]:
    """Mail that arrived since `since_iso` (not sent by me, no drafts or chats). Newest first. Raises GwsError when the
    account can't be read: that is never the same as no mail."""
    limit = max(1, min(int(limit), MAX_LIST))
    try:
        since = int(to_epoch(since_iso))
        q = f"after:{since} -in:sent -in:drafts -in:chats"
        if query:
            q += f" {query}"
        listing = gws.run_gws(account, ["gmail", "users", "messages", "list",
                                 *json_params(userId="me", maxResults=limit, q=q)])
    except (GwsError, ValueError) as e:
        log.warning("new_mail(%s) failed: %s", account, e)
        raise GwsError(str(e)) from None
    ids = [m["id"] for m in (listing.get("messages") or [])[:limit] if m.get("id")]

    def fetch(mid):
        try:
            return _mail_meta(gws.run_gws(account, ["gmail", "users", "messages", "get", *json_params(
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


def clean_body(text: str, cap: int = BODY_CAP) -> str:
    """Drop quoted lines (">") and the signature after the standard "-- " line, collapse blank lines, cap the length."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = t.split("\n-- \n", 1)[0]
    t = "\n".join(line for line in t.split("\n") if not line.lstrip().startswith(">"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if len(t) > cap:
        t = t[:cap].rstrip() + "\n[... cut, message is longer]"
    return t


def read_mail(account: str, id: str) -> dict:
    """Full text of one message (quotes and signature stripped, capped) plus its headers."""
    try:
        m = gws.run_gws(account, ["gmail", "users", "messages", "get", *json_params(userId="me", id=id, format="full")])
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


MAX_ATTACHMENT = 20 * 1024 * 1024        # bytes of all attachments of one mail


def _plain_file(raw: str) -> Path:
    """A plain file the user could have named: never one in a hidden folder (keys, sign-ins). Raises GwsError."""
    p = Path(os.path.expanduser(str(raw)))
    try:
        real, home = p.resolve(strict=True), Path.home().resolve()
        hidden = real.is_relative_to(home) and any(x.startswith(".") for x in real.relative_to(home).parts)
        if real.is_file() and not hidden:
            return real
    except OSError:
        pass
    raise GwsError(f"I can't use {p.name or raw}: it is not a file I may read.")


def _attach(msg: EmailMessage, paths: list[str]) -> None:
    total = 0
    for raw in paths or []:
        real = _plain_file(raw)
        total += real.stat().st_size
        if total > MAX_ATTACHMENT:
            raise GwsError("The attachments are over 20 MB together; Gmail would refuse them.")
        kind = mimetypes.guess_type(real.name)[0] or "application/octet-stream"
        main, _, sub = kind.partition("/")
        msg.add_attachment(real.read_bytes(), maintype=main, subtype=sub or "octet-stream", filename=real.name)


def _raw_message(to: str, subject: str, body: str, extra_headers: dict | None = None, attachments: list[str] | None = None) -> str:
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    for k, v in (extra_headers or {}).items():
        if v:
            msg[k] = v
    msg.set_content(body)
    _attach(msg, attachments or [])
    return base64.urlsafe_b64encode(msg.as_bytes()).decode().rstrip("=")


def _compose(account: str, to: str, subject: str, body: str, in_reply_to: str | None, attachments: list[str] | None,
             cc: str = "") -> tuple[dict, str, str]:
    """(the Gmail message {"raw", "threadId"?}, to, subject). Raises GwsError."""
    extra = {"Cc": cc}
    thread_id = None
    if in_reply_to:
        orig = gws.run_gws(account, ["gmail", "users", "messages", "get", *json_params(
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
        raise GwsError("I need someone to send it to.")
    message = {"raw": _raw_message(to, subject, body, extra, attachments)}
    if thread_id:
        message["threadId"] = thread_id
    return message, to, subject


def create_draft(account: str, to: str, subject: str, body: str, in_reply_to: str | None = None,
                 attachments: list[str] | None = None, cc: str = "") -> dict:
    """Create a Gmail draft. Never sends. `in_reply_to` is the Gmail message id being answered;
    the draft then joins that thread with the right In-Reply-To and References headers."""
    try:
        message, to, subject = _compose(account, to, subject, body, in_reply_to, attachments, cc)
        res = gws.run_gws(account, ["gmail", "users", "drafts", "create", *json_params(userId="me"),
                             "--json", json.dumps({"message": message})])
    except GwsError as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "account": gws.resolve_account(account)[0],
        "draft_id": res.get("id", ""),
        "message_id": (res.get("message") or {}).get("id", ""),
        "thread_id": (res.get("message") or {}).get("threadId", message.get("threadId", "")),
        "to": to,
        "subject": subject,
    }


def send_mail(account: str, to: str, subject: str, body: str, in_reply_to: str | None = None,
              attachments: list[str] | None = None, cc: str = "") -> dict:
    """Send a mail now, with attachments when given. The caller has the person's yes for this send."""
    try:
        message, to, subject = _compose(account, to, subject, body, in_reply_to, attachments, cc)
        res = gws.run_gws(account, ["gmail", "users", "messages", "send", *json_params(userId="me"), "--json", json.dumps(message)])
    except GwsError as e:
        return {"ok": False, "error": str(e)}
    log.info("mail sent on %s account", gws.resolve_account(account)[0])
    return {"ok": True, "account": gws.resolve_account(account)[0], "message_id": res.get("id", ""), "thread_id": res.get("threadId", ""),
            "to": to, "subject": subject}


def send_draft(account: str, draft_id: str) -> dict:
    """Send an existing draft."""
    if not draft_id:
        return {"ok": False, "error": "No draft id given."}
    try:
        res = gws.run_gws(account, ["gmail", "users", "drafts", "send", *json_params(userId="me"),
                             "--json", json.dumps({"id": draft_id})])
    except GwsError as e:
        return {"ok": False, "error": str(e)}
    log.info("draft sent on %s account", gws.resolve_account(account)[0])
    return {"ok": True, "message_id": res.get("id", ""), "thread_id": res.get("threadId", ""),
            "labels": res.get("labelIds", [])}


def search_mail(account: str, words: str, limit: int = 4) -> list[dict]:
    """The newest mail that a Gmail search finds, with its text. Raises GwsError."""
    listing = gws.run_gws(account, ["gmail", "users", "messages", "list",
                             *json_params(userId="me", maxResults=limit, q=f"({words}) -in:drafts -in:spam -in:trash")])
    ids = [m["id"] for m in (listing.get("messages") or [])[:limit] if m.get("id")]
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        mails = [m for m in pool.map(lambda i: read_mail(account, i), ids) if m["ok"]]
    return [{"id": m["id"], "title": m["subject"], "who": f"{m['from']} to {m['to']}", "when": m["date"], "text": m["body"],
             "link": f"https://mail.google.com/mail/#all/{m['thread_id']}"} for m in mails]


def search_files(account: str, words: str, limit: int = 5) -> list[dict]:
    """Files in Google Drive whose name or text has the words: what they are called, not what they say. Raises GwsError."""
    quoted = words.replace("\\", "\\\\").replace("'", "\\'")
    found = gws.run_gws(account, ["drive", "files", "list", *json_params(
        q=f"fullText contains '{quoted}' and trashed = false", pageSize=limit,
        fields="files(id,name,modifiedTime,webViewLink,description,lastModifyingUser(displayName))")])
    return [{"id": f.get("id", ""), "title": f.get("name", ""), "who": (f.get("lastModifyingUser") or {}).get("displayName", ""),
             "when": f.get("modifiedTime", ""), "text": f.get("description", ""), "link": f.get("webViewLink", "")}
            for f in found.get("files") or []]
