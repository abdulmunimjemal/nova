"""Offline tests for novakit/integrations/connectors/: gws subprocess and HTTP are mocked. No real mail is read or sent."""
import base64
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novakit.integrations import connectors  # noqa: E402
from novakit.integrations.connectors import _common, google, notion, slack  # noqa: E402


# ------------------------------------------------------------------ helpers

class FakeGws:
    """Replaces subprocess.run for gws. `routes` maps a key found in argv to a JSON reply."""

    def __init__(self, routes, rc=0):
        self.routes, self.rc, self.calls = routes, rc, []

    def __call__(self, argv, env=None, capture_output=None, text=None, timeout=None):
        assert timeout and timeout <= 60, "every gws call needs a timeout"
        self.calls.append({"argv": argv, "env": env})
        joined = " ".join(argv)
        for key, reply in self.routes.items():
            if key in joined:
                if callable(reply):
                    reply = reply(argv)
                rc = 1 if isinstance(reply, dict) and "error" in reply else self.rc
                return subprocess.CompletedProcess(argv, rc, json.dumps(reply), "Using keyring backend: keyring\n")
        raise AssertionError(f"unexpected gws call: {joined}")

    def params(self, i):
        argv = self.calls[i]["argv"]
        return json.loads(argv[argv.index("--params") + 1])

    def body(self, i):
        argv = self.calls[i]["argv"]
        return json.loads(argv[argv.index("--json") + 1])


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "CONFIG_FILE", tmp_path / "connectors.json")
    monkeypatch.setattr(_common, "KEYS_DIR", tmp_path / "keys")
    monkeypatch.setattr(google, "_gws_path", lambda: "/usr/bin/gws")
    monkeypatch.setattr(google, "CONFIG_ROOT", tmp_path / "config")     # never the real ~/.config
    for folder in ("gws-personal", "gws-work"):
        (tmp_path / "config" / folder).mkdir(parents=True)
        (tmp_path / "config" / folder / "credentials.enc").touch()
    (tmp_path / "keys").mkdir()
    yield tmp_path


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def meta_msg(mid, minutes_ago=5, labels=("INBOX", "UNREAD")):
    ms = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)).timestamp() * 1000)
    return {"id": mid, "threadId": "t" + mid, "internalDate": str(ms), "labelIds": list(labels),
            "snippet": "Hi &amp; hello", "payload": {"mimeType": "text/plain", "headers": [
                {"name": "From", "value": "Sam <sam@x.com>"}, {"name": "To", "value": "me@y.com"},
                {"name": "Subject", "value": f"Subject {mid}"}, {"name": "Date", "value": "x"}]}}


# ------------------------------------------------------------------ google

def test_accounts_and_env(monkeypatch):
    assert google.accounts() == ["personal", "work"]          # found on disk: gws-personal and gws-work
    fake = FakeGws({"messages list": {"resultSizeEstimate": 0}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    assert google.new_mail("personal", "2026-12-16T08:00:00Z") == []
    env = fake.calls[0]["env"]
    assert env["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"].endswith("config/gws-personal")
    assert "GOOGLE_WORKSPACE_PROJECT_ID" not in env      # a quota project is the user's own, set in connectors.json
    google.new_mail("google_work", "2026-12-16T08:00:00Z")
    env = fake.calls[1]["env"]
    assert env["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"].endswith("config/gws-work")
    assert "GOOGLE_WORKSPACE_PROJECT_ID" not in env


def test_accounts_found_named_and_default(isolate):
    cfg = isolate / "config"
    for folder in ("gws-personal", "gws-work"):
        (cfg / folder / "credentials.enc").unlink()
        (cfg / folder).rmdir()
    assert google.signed_in() == [] and not google.configured()
    assert google.accounts() == ["default"]                     # nothing set up: the status can still explain
    (cfg / "gws").mkdir()
    (cfg / "gws-School").mkdir()
    (cfg / "gws-bad name").mkdir()
    assert google.accounts() == ["default", "school"]
    (isolate / "connectors.json").write_text(json.dumps(        # the user's own name for a found folder
        {"google": {"accounts": {"main": {"config_dir": str(cfg / "gws")}}}}))
    assert google.accounts() == ["school", "main"]
    assert google._resolve("google_main")[1]["config_dir"] == str(cfg / "gws")


def test_config_override(isolate, monkeypatch):
    (isolate / "connectors.json").write_text(json.dumps(
        {"google": {"accounts": {"personal": {"quota_project": "other-proj"}}}}))
    fake = FakeGws({"messages list": {}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    google.new_mail("personal", "2026-12-16T08:00:00Z")
    assert fake.calls[0]["env"]["GOOGLE_WORKSPACE_PROJECT_ID"] == "other-proj"


def test_new_mail_parses_and_filters(monkeypatch):
    fake = FakeGws({
        "messages list": {"messages": [{"id": "a"}, {"id": "b"}, {"id": "old"}]},
        '"id": "a"': meta_msg("a", 5),
        '"id": "b"': meta_msg("b", 1, labels=("INBOX",)),
        '"id": "old"': meta_msg("old", 600),
    })
    monkeypatch.setattr(google.subprocess, "run", fake)
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=30)).isoformat()
    out = google.new_mail("work", since, limit=5)
    assert [m["id"] for m in out] == ["b", "a"]  # newest first, old one dropped
    a = out[1]
    assert a["from"] == "Sam <sam@x.com>" and a["subject"] == "Subject a" and a["thread_id"] == "ta"
    assert a["unread"] is True and out[0]["unread"] is False and a["snippet"] == "Hi & hello"
    q = fake.params(0)
    assert q["maxResults"] == 5 and q["q"].startswith("after:") and "-in:sent" in q["q"]


def test_list_is_capped(monkeypatch):
    fake = FakeGws({"messages list": {}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    google.new_mail("work", "2026-12-16T08:00:00Z", limit=500)
    assert fake.params(0)["maxResults"] == google.MAX_LIST


def test_errors_are_friendly_and_never_an_empty_list(monkeypatch):
    fake = FakeGws({"messages list": {"error": {"code": 400, "message": "invalid_grant: invalid_rapt"}}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    with pytest.raises(google.GwsError) as e:
        google.new_mail("work", "2026-12-16T08:00:00Z")
    assert "gws auth login" in str(e.value) and "expired" in str(e.value)


def test_timeout_is_handled(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("gws", 40)
    monkeypatch.setattr(google.subprocess, "run", boom)
    with pytest.raises(google.GwsError, match="longer than"):
        google.events("work", "2026-12-16T00:00:00Z", "2026-12-17T00:00:00Z")


def test_unknown_account_and_missing_gws(monkeypatch):
    with pytest.raises(google.GwsError, match="don't know"):
        google.new_mail("nope", "2026-12-16T08:00:00Z")
    monkeypatch.setattr(google, "_gws_path", lambda: None)
    with pytest.raises(google.GwsError, match="not installed"):
        google._run("work", ["auth", "status"])


def test_read_mail_body_strips_quotes_and_caps(monkeypatch):
    long_text = "Line one of the reply.\n\nSecond paragraph.\n\nOn Mon, 15 Dec 2026 at 10:00, Bob <b@x.com> wrote:\n> old text\n> more"
    msg = {"id": "m1", "threadId": "t1", "labelIds": ["INBOX"], "snippet": "s", "payload": {
        "mimeType": "multipart/mixed", "headers": [
            {"name": "From", "value": "Bob <b@x.com>"}, {"name": "Subject", "value": "Hello"},
            {"name": "Message-ID", "value": "<abc@x.com>"}, {"name": "X-Secret", "value": "zzz"}],
        "parts": [
            {"mimeType": "multipart/alternative", "parts": [
                {"mimeType": "text/plain", "body": {"data": b64(long_text)}},
                {"mimeType": "text/html", "body": {"data": b64("<p>html</p>")}}]},
            {"mimeType": "application/pdf", "filename": "a.pdf", "body": {"size": 10}}]}}
    fake = FakeGws({"messages get": msg})
    monkeypatch.setattr(google.subprocess, "run", fake)
    r = google.read_mail("work", "m1")
    assert r["ok"] and r["subject"] == "Hello" and r["thread_id"] == "t1"
    assert "Second paragraph." in r["body"] and "old text" not in r["body"] and "wrote:" not in r["body"]
    assert r["attachments"] == [{"filename": "a.pdf", "mime": "application/pdf", "size": 10}]
    assert "X-Secret" not in r["headers"] and r["headers"]["Message-ID"] == "<abc@x.com>"
    assert fake.params(0)["format"] == "full"


def test_read_mail_html_only_and_cap():
    assert google.html_to_text("<style>x{}</style><p>Hi <b>there</b></p><p>Bye</p>") == "Hi there\nBye"
    body = google.clean_body("word " * 5000)
    assert len(body) <= google.BODY_CAP + 40 and body.endswith("longer]")
    assert google.clean_body("Thanks!\n-- \nSam, CEO\nPhone 123") == "Thanks!"
    assert google.clean_body("Ok\n\nSent from my iPhone") == "Ok"


def test_create_draft_reply_never_sends(monkeypatch):
    orig = {"id": "m1", "threadId": "t9", "payload": {"headers": [
        {"name": "Message-ID", "value": "<orig@x.com>"}, {"name": "Subject", "value": "Plans"},
        {"name": "From", "value": "Bob <b@x.com>"}]}}
    fake = FakeGws({"messages get": orig,
                    "drafts create": {"id": "d1", "message": {"id": "m2", "threadId": "t9"}}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    r = google.create_draft("personal", "", "", "Sounds good.", in_reply_to="m1")
    assert r == {"ok": True, "account": "personal", "draft_id": "d1", "message_id": "m2",
                 "thread_id": "t9", "to": "Bob <b@x.com>", "subject": "Re: Plans"}
    assert not any("send" in " ".join(c["argv"]) for c in fake.calls)
    body = fake.body(1)
    assert body["message"]["threadId"] == "t9"
    raw = base64.urlsafe_b64decode(body["message"]["raw"] + "==").decode()
    assert "In-Reply-To: <orig@x.com>" in raw and "References: <orig@x.com>" in raw
    assert "To: Bob <b@x.com>" in raw and "Sounds good." in raw


def test_create_draft_new_and_errors(monkeypatch):
    fake = FakeGws({"drafts create": {"id": "d2", "message": {"id": "m3", "threadId": "t3"}}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    r = google.create_draft("work", "a@b.com", "Hi", "Body")
    assert r["ok"] and r["draft_id"] == "d2" and len(fake.calls) == 1
    assert google.create_draft("work", "", "Hi", "Body")["ok"] is False


def test_send_draft_mocked(monkeypatch):
    fake = FakeGws({"drafts send": {"id": "sent1", "threadId": "t1", "labelIds": ["SENT"]}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    r = google.send_draft("work", "d1")
    assert r == {"ok": True, "message_id": "sent1", "thread_id": "t1", "labels": ["SENT"]}
    assert fake.body(0) == {"id": "d1"}
    assert google.send_draft("work", "")["ok"] is False


def test_events_parse(monkeypatch):
    items = [
        {"id": "e1", "summary": "Standup", "status": "confirmed",
         "start": {"dateTime": "2026-12-16T09:00:00+04:00"}, "end": {"dateTime": "2026-12-16T09:15:00+04:00"},
         "hangoutLink": "https://meet.google.com/x", "htmlLink": "h",
         "attendees": [{"email": "me@y.com", "self": True, "responseStatus": "accepted"},
                       {"email": "room@r", "resource": True}, {"email": "a@x.com", "displayName": "Ann"}]},
        {"id": "e2", "status": "cancelled", "start": {"date": "2026-12-16"}, "end": {"date": "2026-12-17"}},
        {"id": "e3", "eventType": "workingLocation", "start": {"date": "2026-12-16"}, "end": {"date": "2026-12-17"}},
        {"id": "e4", "summary": "Holiday", "start": {"date": "2026-12-16"}, "end": {"date": "2026-12-17"}},
    ]
    fake = FakeGws({"events list": {"items": items}})
    monkeypatch.setattr(google.subprocess, "run", fake)
    out = google.events("work", "2026-12-16T00:00:00+04:00", "2026-12-17T00:00:00+04:00")
    assert [e["id"] for e in out] == ["e1", "e4"]
    e1 = out[0]
    assert e1["title"] == "Standup" and e1["link"] == "https://meet.google.com/x"
    assert e1["attendees"] == ["me@y.com", "Ann"] and e1["my_response"] == "accepted" and not e1["all_day"]
    assert out[1]["all_day"] and out[1]["start"] == "2026-12-16"
    p = fake.params(0)
    assert p["singleEvents"] is True and p["calendarId"] == "primary" and p["maxResults"] <= google.MAX_EVENTS


def test_redact():
    s = "token ya29.abcDEF-123 and xoxp-1-2-3 and ntn_abc123 and Bearer zzz"
    r = _common.redact(s)
    assert "ya29" not in r and "xoxp" not in r and "ntn_" not in r and "zzz" not in r


# ------------------------------------------------------------------ slack

class FakeHttp:
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def __call__(self, method, url, headers=None, body=None, timeout=None):
        self.calls.append((method, url, headers, body))
        return self.handler(method, url, body)


def test_slack_missing_token_gives_steps():
    st = slack.status()
    assert "api.slack.com/apps" in st and "User Token Scopes" in st and "search:read" in st
    assert slack.digest_since("2026-12-16T00:00:00Z") == []


def test_slack_rejects_bot_token(isolate):
    (isolate / "keys" / "slack").write_text("xoxb-123\n")
    assert "xoxp-" in slack.status()


def test_slack_status_bad_token(isolate, monkeypatch):
    (isolate / "keys" / "slack").write_text("xoxp-secret\n")
    monkeypatch.setattr(slack, "http_json", FakeHttp(lambda m, u, b: {"ok": False, "error": "invalid_auth"}))
    st = slack.status()
    assert "no longer works" in st and "xoxp-secret" not in st


def test_slack_digest(isolate, monkeypatch):
    (isolate / "keys" / "slack").write_text("xoxp-secret\n")
    since = dt.datetime(2026, 12, 16, 8, 0, tzinfo=dt.timezone.utc)
    s0 = since.timestamp()

    def handler(method, url, body):
        if "auth.test" in url:
            return {"ok": True, "user_id": "UME", "team": "Northwind"}
        if "search.messages" in url:
            assert "%3C%40UME%3E" in url  # <@UME>
            return {"ok": True, "messages": {"matches": [
                {"ts": f"{s0 + 60:.6f}", "user": "U1", "text": "hey <@UME> look", "permalink": "p",
                 "channel": {"id": "C1", "name": "general"}},
                {"ts": f"{s0 - 60:.6f}", "user": "U1", "text": "too old", "channel": {"id": "C1", "name": "general"}}]}}
        if "conversations.list" in url:
            return {"ok": True, "channels": [{"id": "D1", "is_im": True, "updated": 5}]}
        if "conversations.history" in url:
            assert "oldest=" in url
            return {"ok": True, "messages": [
                {"ts": f"{s0 + 120:.6f}", "user": "U2", "text": "can you call me"},
                {"ts": f"{s0 + 130:.6f}", "user": "UME", "text": "my own"}]}
        if "users.info" in url:
            uid = url.split("user=")[1]
            return {"ok": True, "user": {"profile": {"display_name": {"U1": "Priya", "U2": "Jordan"}[uid]}}}
        raise AssertionError(url)

    fake = FakeHttp(handler)
    monkeypatch.setattr(slack, "http_json", fake)
    out = slack.digest_since(since.isoformat())
    assert [(i["kind"], i["from"], i["text"]) for i in out] == [
        ("dm", "Jordan", "can you call me"), ("mention", "Priya", "hey <@UME> look")]
    assert all(i["source"] == "slack" and i["account"] == "Northwind" and i["id"] for i in out)
    assert all(c[2]["Authorization"] == "Bearer xoxp-secret" and c[0] == "GET" for c in fake.calls)
    assert not any(m in c[1] for c in fake.calls for m in ("chat.post", "reactions.add", "conversations.mark"))


def test_slack_missing_scope(isolate, monkeypatch):
    (isolate / "keys" / "slack").write_text("xoxp-secret\n")
    monkeypatch.setattr(slack, "http_json", FakeHttp(
        lambda m, u, b: {"ok": False, "error": "missing_scope", "needed": "search:read"}))
    assert "search:read" in slack.status()


# ------------------------------------------------------------------ notion

def test_notion_missing_token_gives_steps():
    st = notion.status()
    assert "notion.so/profile/integrations" in st and "Connections" in st and "Read content" in st
    assert notion.digest_since("2026-12-16T00:00:00Z") == []


def _page(pid, edited, props, editor="U9", parent="database_id"):
    return {"object": "page", "id": pid, "last_edited_time": edited, "url": f"https://notion.so/{pid}",
            "last_edited_by": {"id": editor}, "parent": {"type": parent}, "properties": props}


def test_notion_digest(isolate, monkeypatch):
    (isolate / "keys" / "notion").write_text("ntn_secret\n")
    (isolate / "connectors.json").write_text(json.dumps({"notion": {"user_emails": ["me@y.com"]}}))
    title = lambda t: {"type": "title", "title": [{"plain_text": t}]}
    pages = [
        _page("p1", "2026-12-16T10:00:00.000Z", {
            "Name": title("Fix login"), "Assignee": {"type": "people", "people": [{"id": "UME"}]},
            "Status": {"type": "status", "status": {"name": "In progress"}},
            "Due date": {"type": "date", "date": {"start": "2026-12-18"}}}),
        _page("p2", "2026-12-16T09:30:00.000Z", {
            "Name": title("Notes"), "Body": {"type": "rich_text", "rich_text": [
                {"type": "mention", "plain_text": "@me", "mention": {"type": "user", "user": {"id": "UME"}}}]}}),
        _page("p3", "2026-12-16T09:00:00.000Z", {"title": title("Team wiki")}, parent="page_id"),
        _page("p4", "2026-12-16T08:30:00.000Z", {"title": title("My own edit")}, editor="UME"),
        _page("p5", "2026-12-16T08:20:00.000Z", {"title": title("Body mention")}),
        _page("old", "2026-12-15T00:00:00.000Z", {"title": title("Old")}),
    ]

    def handler(method, url, body):
        if url.endswith("users?page_size=100"):
            return {"results": [{"id": "UME", "type": "person", "person": {"email": "Me@Y.com"}},
                                {"id": "U9", "type": "person", "person": {"email": "o@y.com"}},
                                {"id": "B1", "type": "bot"}], "has_more": False}
        if url.endswith("/search"):
            assert method == "POST" and body["sort"]["timestamp"] == "last_edited_time"
            return {"results": pages, "has_more": True, "next_cursor": "c2"}
        if "/blocks/p5/children" in url:
            return {"results": [{"type": "paragraph", "paragraph": {"rich_text": [
                {"type": "mention", "mention": {"type": "user", "user": {"id": "UME"}}}]}}]}
        if "/blocks/" in url:
            return {"results": []}
        raise AssertionError(url)

    fake = FakeHttp(handler)
    monkeypatch.setattr(notion, "http_json", fake)
    out = notion.digest_since("2026-12-16T08:00:00Z")
    kinds = {i["id"]: i["kind"] for i in out}
    assert kinds == {"p1": "assigned", "p2": "mentioned", "p5": "mentioned", "p3": "changed"}
    p1 = next(i for i in out if i["id"] == "p1")
    assert p1["status"] == "In progress" and p1["due"] == "2026-12-18" and "Fix login" in p1["text"]
    assert all(i["source"] == "notion" and i["text"] for i in out)
    assert sum(1 for c in fake.calls if c[1].endswith("/search")) == 1  # stopped at the old page
    assert all(c[0] in ("GET", "POST") for c in fake.calls)
    assert not any("pages/" in c[1] and c[0] == "PATCH" for c in fake.calls)


def test_notion_status_messages(isolate, monkeypatch):
    (isolate / "keys" / "notion").write_text("ntn_secret\n")

    def unauthorized(m, u, b):
        raise _common.HttpError(401, "API token is invalid.")
    monkeypatch.setattr(notion, "http_json", FakeHttp(unauthorized))
    assert "no longer works" in notion.status()
    monkeypatch.setattr(notion, "http_json", FakeHttp(
        lambda m, u, b: {"results": []} if u.endswith("search") else {"object": "user"}))
    assert "no pages are shared" in notion.status()


# ------------------------------------------------------------------ package

def test_no_em_dashes_in_connectors():
    root = Path(__file__).resolve().parents[1]
    files = list((root / "novakit" / "integrations" / "connectors").glob("*.py"))
    assert len(files) >= 4                      # the folder moved once and this loop checked nothing
    for p in files + [Path(__file__)]:
        assert chr(0x2014) not in p.read_text(), p


# ------------------------------------------------------------------ looking things up

def test_every_connected_place_can_be_searched(isolate, monkeypatch):
    google._reads_files.cache_clear()
    fake = FakeGws({
        "auth status": lambda argv: {"scopes": ["https://www.googleapis.com/auth/drive.readonly"]},
        "messages list": {"messages": [{"id": "m1"}]},
        "messages get": {"id": "m1", "threadId": "t1", "payload": {"mimeType": "text/plain", "body": {"data": b64("It comes on Monday.")},
                         "headers": [{"name": "From", "value": "bank@example.com"}, {"name": "Subject", "value": "Test account"}]}},
        "files list": {"files": [{"id": "f1", "name": "Launch plan", "webViewLink": "https://example.com/f1"}]}})
    monkeypatch.setattr(subprocess, "run", fake)
    assert [(x.name, x.label) for x in connectors.lookups()] == [
        ("mail", "Gmail (personal)"), ("files", "Google Drive (personal)"), ("mail", "Gmail (work)"), ("files", "Google Drive (work)")]
    mail, files = connectors.lookups()[:2]
    found = mail.find("from:bank")[0]
    assert found["text"] == "It comes on Monday." and found["title"] == "Test account" and found["link"].endswith("/t1")
    assert files.find("Maya's plan")[0]["title"] == "Launch plan"
    assert r"Maya\'s plan" in fake.params(-1)["q"] and "trashed = false" in fake.params(-1)["q"]
    google._reads_files.cache_clear()


def test_files_are_not_offered_without_the_permission(isolate, monkeypatch):
    google._reads_files.cache_clear()
    monkeypatch.setattr(subprocess, "run", FakeGws({"auth status": {"scopes": ["https://www.googleapis.com/auth/gmail.modify"]}}))
    assert {x.name for x in connectors.lookups()} == {"mail"}
    google._reads_files.cache_clear()


def test_slack_and_notion_are_searched(isolate, monkeypatch):
    for name in ("slack", "notion"):
        (isolate / "keys" / name).write_text("token")
    monkeypatch.setattr(slack, "_call", lambda token, method, **kw: {"messages": {"matches": [
        {"ts": "1760000000.1", "text": kw["query"], "username": "maya", "channel": {"id": "C1", "name": "launch"}, "permalink": "https://example.com/s"}]}})
    monkeypatch.setattr(notion, "_call", lambda token, method, path, body=None: {"results": [
        {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "Step one"}]}}]} if "blocks" in path else {"results": [
            {"id": "p1", "url": "https://example.com/n", "properties": {"Name": {"type": "title", "title": [{"plain_text": "Plan"}]}}}]})
    assert slack.lookups()[0].find("bank")[0] | {"when": ""} == {"id": "C1:1760000000.1", "title": "#launch", "who": "maya", "when": "",
                                                                 "text": "bank", "link": "https://example.com/s"}
    assert notion.lookups()[0].find("plan")[0]["text"] == "Step one"
