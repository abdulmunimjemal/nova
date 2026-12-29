"""Writes in Google through the same layer as every other service: found by the scan, chosen by the tool's own declared schema, run in
the right account, and only when the job is to change something. Fake runner: no gws, no network, nothing of this Mac."""
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novakit.integrations import service_accounts as A  # noqa: E402
from novakit.integrations.connectors import google  # noqa: E402
from novakit.integrations.connectors import google_gws as Ggws  # noqa: E402
from tests.test_service_links import world  # noqa: E402
from tests.test_service_loop import Model, say, use  # noqa: E402

PLACES = [{"id": "google:default", "name": "google", "agent": "google", "dir": "", "of": ""},
          {"id": "google:work", "name": "google work", "agent": "google", "dir": "", "of": ""}]
MAIL = {"default": "me@home.org", "work": "me@corp.org"}


def with_google(tmp_path, places=PLACES):
    d, home = world(tmp_path, program=False)
    ran = []
    links = d.services.links
    links.google = lambda: list(places)
    links._google_email = lambda n: MAIL[n]
    links._google_run = lambda account, tool, args: ran.append((account, tool, args)) or (json.dumps({"id": "e1"}), False)
    d.services.ask = Model(say("x"))
    d.services.scan()
    return d, ran


def test_the_scan_lists_the_tools_with_what_only_reads(tmp_path):
    d, _ = with_google(tmp_path, PLACES[:1])
    row = next(r for r in A.known(d.home) if r["account"]["agent"] == "google")
    assert sorted(row["read"]) == ["google_read", "google_schema"] and "google_change" in row["tools"] and "google_send_mail" in row["tools"]
    assert row["who"] == "me@home.org" and row["holds"] == [] and not row["watch"]         # mail and calendar are read elsewhere
    d.shutdown()


def test_an_event_is_made_with_the_apis_own_method_in_the_one_account(tmp_path):
    d, ran = with_google(tmp_path, PLACES[:1])
    body = {"summary": "Lunch", "start": {"dateTime": "2026-12-26T12:00:00+04:00"}, "end": {"dateTime": "2026-12-26T13:00:00+04:00"}}
    d.services.ask = Model(say(use("call", tool="google_change", inputs=json.dumps(
        {"method": "calendar.events.insert", "params": {"calendarId": "primary"}, "body": body}))), say("Spoken summary: made."))
    assert d.do("Lunch tomorrow at noon", ["google"], changes=True, wait=True) == "made."
    assert ran == [("default", "google_change", {"method": "calendar.events.insert", "params": {"calendarId": "primary"}, "body": body})]
    d.shutdown()


def test_a_look_up_cannot_use_the_tools_that_change(tmp_path):
    d, ran = with_google(tmp_path, PLACES[:1])
    d.services.ask = Model(say(use("call", tool="google_change", inputs='{"method":"drive.files.delete"}')), say("Spoken summary: no."))
    d.do("Look", ["google"], changes=False, wait=True)
    assert ran == []
    d.shutdown()


def test_with_two_accounts_a_change_needs_the_one_to_use(tmp_path):
    d, ran = with_google(tmp_path)
    out = d.do("Post it", ["google"], changes=True, wait=True)
    assert out.startswith("Not started") and "google work" in out and ran == []
    d.services.ask = Model(say(use("call", tool="google_send_mail", inputs=json.dumps(
        {"subject": "S", "body": "B", "send": False, "to": "a@b.c", "attachments": ["/x/y.pdf"]}))), say("Spoken summary: saved."))
    assert d.do("Draft it", ["google"], changes=True, wait=True, account="work") == "saved."
    assert [(a, t) for a, t, _ in ran] == [("work", "google_send_mail")]
    d.shutdown()


def test_the_same_address_in_two_ways_is_one_account_and_the_direct_one_is_used(tmp_path):
    d, ran = with_google(tmp_path, PLACES[:1])
    row = {"label": "Google", "read": [], "tools": ["x"], "ok": True, "state": "ok", "watch": False, "look_for": "", "holds": []}
    (d.home / ".claude.json").write_text("{}")
    A.keep(A.accounts("claude", d.home)[0], {"name": "claude", "agent": "claude", "email": "ME@home.org", "at": "", "sig": "", "services": {"google": row}})
    d.services.ask = Model(say(use("call", tool="google_schema", inputs='{"method":"calendar.events.insert"}')), say("Spoken summary: ok."))
    assert d.do("Check", ["google"], changes=True, wait=True) == "ok."
    assert ran and ran[0][0] == "default"
    d.shutdown()


# ---- the tools themselves
class Gws:
    def __init__(self):
        self.calls = []

    def __call__(self, account, args, timeout=0):
        self.calls.append(args)
        return {"id": "m1", "threadId": "t1"}


def test_mail_with_an_attachment_is_one_send(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / "report.pdf").write_bytes(b"%PDF-1.4 hi")
    gws = Gws()
    monkeypatch.setattr(Ggws, "run_gws", gws)
    monkeypatch.setattr(Ggws, "resolve_account", lambda a: (a, {}))
    text, bad = google.call_tool("work", "google_send_mail", {"to": "a@b.c", "subject": "Report", "body": "See", "send": True,
                                                              "attachments": [str(tmp_path / "report.pdf")]})
    assert not bad and gws.calls[0][:4] == ["gmail", "users", "messages", "send"] and len(gws.calls) == 1
    raw = base64.urlsafe_b64decode(json.loads(gws.calls[0][gws.calls[0].index("--json") + 1])["raw"] + "==").decode()
    assert 'filename="report.pdf"' in raw and "To: a@b.c" in raw


def test_not_sending_makes_a_draft_and_hidden_files_are_never_attached(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id").write_text("secret")
    gws = Gws()
    monkeypatch.setattr(Ggws, "run_gws", gws)
    monkeypatch.setattr(Ggws, "resolve_account", lambda a: (a, {}))
    text, bad = google.call_tool("work", "google_send_mail", {"to": "a@b.c", "subject": "S", "body": "B", "send": False,
                                                              "attachments": [str(tmp_path / ".ssh" / "id")]})
    assert bad and "not a file I may read" in text and not gws.calls
    text, bad = google.call_tool("work", "google_send_mail", {"to": "a@b.c", "subject": "S", "body": "B", "send": False})
    assert not bad and gws.calls[0][:4] == ["gmail", "users", "drafts", "create"]


def test_google_read_refuses_a_method_that_changes_and_methods_are_checked(monkeypatch):
    gws = Gws()
    monkeypatch.setattr(Ggws, "run_gws", gws)
    assert google.call_tool("w", "google_read", {"method": "drive.files.delete"})[1] is True
    assert google.call_tool("w", "google_change", {"method": "x; rm -rf"})[1] is True
    assert not gws.calls
    assert google.call_tool("w", "google_read", {"method": "calendar.events.list", "params": {"calendarId": "primary"}})[1] is False
    assert gws.calls[0][:3] == ["calendar", "events", "list"]
