"""Google (Gmail and Calendar) through the locally installed `gws` CLI (googleworkspace/cli 0.22.x).

Each account is one gws config folder, passed to gws through the env var GOOGLE_WORKSPACE_CLI_CONFIG_DIR.
Accounts are found on disk: ~/.config/gws is the account "default", and every ~/.config/gws-NAME folder is the
account NAME (for example ~/.config/gws-school is "school"). With no folder at all, "default" is still listed so
the status can say how to sign in.

Each account can also name a GCP quota project (GOOGLE_WORKSPACE_PROJECT_ID), needed when the OAuth client lives
in a project the account may not use. Add, rename or change accounts in ~/.config/voice-assistant/connectors.json:
  {"google": {"accounts": {"school": {"config_dir": "~/.config/gws-school", "quota_project": "..."}}}}
A name given there for a folder that was found replaces the found name.

Rules: read and draft freely; send_draft sends what the person asked to be sent.
Every call has a timeout; bodies and lists are capped. Nothing here prints tokens.
"""
from __future__ import annotations

import email.utils
import functools
import json
import re


from ._common import Lookup, parse_iso
from novakit.integrations.connectors import google_gws as gws
from novakit.integrations.connectors.google_gws import GwsError, MAX_ATTENDEES, MAX_EVENTS, _SKIP_EVENT_TYPES, json_params, log, signed_in
# Used as this module's own functions by mailcal.Source and first_run (google.new_mail and the rest).
from novakit.integrations.connectors.google_gws import accounts  # noqa: F401
from novakit.integrations.connectors.google_mail import new_mail, read_mail, send_draft  # noqa: F401
from novakit.integrations.connectors.google_mail import _plain_file, create_draft, search_files, search_mail, send_mail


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


def events(account: str, start_iso, end_iso, limit: int = MAX_EVENTS) -> list[dict]:
    """Events on the primary calendar between two times, in start order. Skips cancelled events and working-location
    markers. Raises GwsError when the account can't be read: that is never the same as a free day."""
    try:
        res = gws.run_gws(account, ["calendar", "events", "list", *json_params(
            calendarId="primary",
            timeMin=parse_iso(start_iso).isoformat(),
            timeMax=parse_iso(end_iso).isoformat(),
            singleEvents=True, orderBy="startTime",
            maxResults=max(1, min(int(limit), MAX_EVENTS)))])
    except (GwsError, ValueError) as e:
        log.warning("events(%s) failed: %s", account, e)
        raise GwsError(str(e)) from None
    out = []
    for ev in res.get("items") or []:
        if ev.get("status") == "cancelled" or ev.get("eventType") in _SKIP_EVENT_TYPES:
            continue
        out.append(_event(ev))
    return out


# ---------------------------------------------------------------- status

def configured() -> bool:
    """Cheap and local, no network and no gws call: gws is installed and at least one account is signed in."""
    return bool(signed_in())


def emails() -> dict[str, str]:
    """{account: its address} for the signed-in Google accounts."""
    out = {}
    for n in signed_in():
        try:
            u = gws.run_gws(n, ["auth", "status"], timeout=20).get("user")
        except GwsError:
            continue
        if u and "@" in u:
            out[n] = email.utils.parseaddr(u)[1].lower() or u.lower()
    return out


def signed_in_emails() -> list[str]:
    """The addresses alone (used to find the user in Notion)."""
    return list(emails().values())


# ---------------------------------------------------------------- tools for the model (reads and writes, any Google API)
# Declared once here, like the tools of an MCP server: a name, its own words, an input schema and whether it only looks.
# service_links.GoogleLink lists them and calls them for the services layer, so the model reaches every Google method (an
# event, a sheet cell, a file, a document) by the API's own schema (google_schema) and not through one path per product.
READ_VERBS = {"list", "get", "batchGet", "export", "search", "query", "getProfile", "getIamPolicy"}
_METHOD = {"type": "string", "description": "The API method as service.resource.method, e.g. calendar.events.insert."}
_JSON = {"type": "object", "description": "A JSON object."}
TOOLS = [
    {"name": "google_schema", "read": True,
     "about": "The exact parameters and request body of one Google API method, from the API itself. Ask before calling a method you are not sure of.",
     "schema": {"type": "object", "properties": {"method": _METHOD}, "required": ["method"]}},
    {"name": "google_read", "read": True,
     "about": "Look something up in Google (mail, calendar, drive, docs, sheets) by any API method that only reads: list, get, search, export.",
     "schema": {"type": "object", "properties": {"method": _METHOD, "params": {**_JSON, "description": "URL and query parameters."},
                                                 "body": {**_JSON, "description": "Request body, when the method takes one."}},
                "required": ["method"]}},
    {"name": "google_change", "read": False,
     "about": "Create or change something in Google by any API method: insert an event, update a sheet, create a file. Not for sending mail "
              "(google_send_mail). Adding people to an event emails them: only when the job asks for it, with sendUpdates in params.",
     "schema": {"type": "object", "properties": {"method": _METHOD, "params": {**_JSON, "description": "URL and query parameters."},
                                                 "body": {**_JSON, "description": "Request body."},
                                                 "upload": {"type": "string", "description": "A local file to upload as the content."}},
                "required": ["method"]}},
    {"name": "google_send_mail", "read": False,
     "about": "Write a mail in Gmail, with files attached. send true sends it now to other people: only when the job asks to send it; "
              "else it is saved as a draft.",
     "schema": {"type": "object", "properties": {
         "to": {"type": "string"}, "cc": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"},
         "attachments": {"type": "array", "items": {"type": "string"}, "description": "Paths of local files to attach."},
         "reply_to": {"type": "string", "description": "The id of the message this answers."},
         "send": {"type": "boolean"}}, "required": ["subject", "body", "send"]}},
]


def _run_method(account: str, args: dict, upload: str = "") -> dict:
    method = str(args.get("method") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9]+(\.[A-Za-z0-9]+){2,3}", method):
        raise GwsError("method must look like service.resource.method, e.g. calendar.events.list.")
    cmd = method.split(".")
    for key, flag in (("params", "--params"), ("body", "--json")):
        v = args.get(key)
        if v is not None and not isinstance(v, dict):
            raise GwsError(f"{key} must be a JSON object.")
        if v:
            cmd += [flag, json.dumps(v)]
    if upload:
        cmd += ["--upload", str(_plain_file(upload))]
    return gws.run_gws(account, cmd)


def call_tool(account: str, tool: str, args: dict) -> tuple[str, bool]:
    """(the answer as text, whether it failed). account: a gws account name."""
    try:
        if tool == "google_schema":
            m = str(args.get("method") or "")
            if not re.fullmatch(r"[A-Za-z0-9]+(\.[A-Za-z0-9]+){2,3}", m):
                raise GwsError("method must look like service.resource.method.")
            out = gws.run_gws(account, ["schema", m])
        elif tool == "google_read":
            if str(args.get("method") or "").rsplit(".", 1)[-1] not in READ_VERBS:
                raise GwsError("That method changes something: use google_change.")
            out = _run_method(account, args)
        elif tool == "google_change":
            out = _run_method(account, args, str(args.get("upload") or ""))
        elif tool == "google_send_mail":
            do = send_mail if args.get("send") is True else create_draft
            out = do(account, str(args.get("to") or ""), str(args.get("subject") or ""), str(args.get("body") or ""),
                     str(args.get("reply_to") or "") or None, [str(x) for x in args.get("attachments") or []], str(args.get("cc") or ""))
            if not out.get("ok"):
                raise GwsError(str(out.get("error")))
        else:
            raise GwsError(f"There is no tool {tool}.")
    except GwsError as e:
        return str(e), True
    return json.dumps(out, ensure_ascii=False)[:60_000], False


# ---------------------------------------------------------------- looking things up
@functools.lru_cache(maxsize=16)
def _reads_files(account: str) -> bool:
    """Did the user let this account's files be read? Raises GwsError."""
    return any("/auth/drive" in s for s in gws.run_gws(account, ["auth", "status"], timeout=20).get("scopes") or [])


def lookups() -> list[Lookup]:
    out = []
    for a in signed_in():
        out.append(Lookup("mail", f"Gmail ({a})", "the person's mail. Words as in a Gmail search: names, subject words, newer_than:60d",
                          functools.partial(search_mail, a)))
        try:
            if _reads_files(a):
                out.append(Lookup("files", f"Google Drive ({a})", "the person's documents, by words in their name or text: only their "
                                  "titles and links come back", functools.partial(search_files, a)))
        except GwsError as e:
            log.warning("no file search for %s: %s", a, e)
    return out
