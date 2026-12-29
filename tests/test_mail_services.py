"""Mail and calendar from services the user connected to a program of theirs, with no other setup."""
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novakit.brain import mail_tools  # noqa: E402
from novakit.integrations import mail_services as MS, mailcal as M  # noqa: E402
from tests.test_mailcal import Accounts, brain  # noqa: E402
from tests.test_proactive import FakeStore  # noqa: E402

NOW = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)      # "in an hour" is today, also when run at 23:30


class Morning(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW


@pytest.fixture(autouse=True)
def morning(monkeypatch):
    monkeypatch.setattr(mail_tools, "datetime", Morning)


def at(**d):
    return (NOW + timedelta(**d)).astimezone().isoformat()


def row(label, holds, agent="codex", who="me@x.org"):
    return {"name": label, "label": label, "read": ["list"], "tools": ["list", "send"], "holds": holds, "who": who,
            "account": {"id": agent + who, "agent": agent, "name": agent}}


class Services:
    """Answers each look from `said`, {label: answer or exception}, and keeps what it was asked."""

    def __init__(self, *rows, **said):
        self.rows, self.said, self.asked, self.hold = list(rows), said, [], None

    def usable(self):
        return self.rows

    def holding(self, kind):
        return [r for r in self.rows if kind in r["holds"]]

    def holds_none(self, row, kind):
        row["holds"].remove(kind)

    def cfg(self):
        return {"every": 60}

    def read(self, rows, prompt, schema, changes=False):
        self.asked.append((rows[0]["account"]["agent"], rows[0]["label"], prompt, changes))
        if self.hold:
            self.hold.wait(5)
        got = self.said[rows[0]["label"]]
        got = got.get(rows[0]["account"]["agent"], got) if isinstance(got, dict) else got
        if isinstance(got, Exception):
            raise got
        return got

    def first(self, chain, do):
        for n, r in enumerate(chain):
            try:
                return do(r)
            except Exception:
                if n == len(chain) - 1:
                    raise


def event(title, start, **more):
    return {"id": title, "title": title, "start": start, "end": "", "attendees": [], "link": "", **more}


def world(tmp_path, services, google=None, now=None):
    b = brain(tmp_path, google or Accounts())
    b.mailcal = M.MailCalendar(google or Accounts(), FakeStore(), now or Morning.now, lambda m: None, services)
    return b


def test_without_any_command_line_tool_the_calendar_comes_from_what_is_connected(tmp_path):
    s = Services(row("Days", ["calendar"]), Days={"items": [event("Lunch", at(hours=2)), event("Trip", at(days=5))], "error": ""})
    b = world(tmp_path, s)
    assert mail_tools.missing(b) == set(mail_tools.MAIL)                        # there is a calendar, and no mail
    out = mail_tools.run(b, "calendar", {"days_ahead": 1})
    assert "Lunch" in out and "Trip" not in out
    assert "Trip" in mail_tools.run(b, "calendar", {"days_ahead": 6}) and len(s.asked) == 1     # one look serves both
    assert not s.asked[0][3]
    mail_tools.run(b, "calendar", {"days_ahead": 40})
    assert len(s.asked) == 2


def test_what_could_not_be_read_is_never_empty(tmp_path):
    s = Services(row("Days", ["calendar"]), row("Post", ["mail"]), Days={"items": [], "error": "the sign-in is over"}, Post=RuntimeError("no net"))
    b = world(tmp_path, s)
    out = mail_tools.run(b, "calendar", {})
    assert "COULD NOT BE READ: Days: the sign-in is over" in out and "Nothing on" not in out
    assert "no net" in mail_tools.run(b, "check_email", {})
    s.said["Days"] = {"items": [], "error": ""}
    assert mail_tools.run(b, "calendar", {}) == "Nothing on the calendar in that window."      # asked again, it is read again


def test_a_service_without_any_calendar_in_it_is_asked_once(tmp_path):
    s = Services(row("Notes", ["calendar", "other"]), row("Days", ["calendar"]), Days={"items": [event("Lunch", at(hours=1))], "error": ""},
                 Notes={"items": [], "error": "connect one first", "none": True})
    b = world(tmp_path, s)
    assert "no calendar is connected in it" in mail_tools.run(b, "calendar", {})
    out = mail_tools.run(b, "calendar", {})
    assert "Lunch" in out and "COULD NOT" not in out and len(s.asked) == 2


def test_a_slow_look_does_not_hold_up_the_turn_and_is_there_next_time(tmp_path, monkeypatch):
    monkeypatch.setattr(MS, "PATIENCE_S", 0.1)
    s = Services(row("Days", ["calendar"]), Days={"items": [event("Lunch", at(hours=1))], "error": ""})
    s.hold = threading.Event()
    b = world(tmp_path, s)
    assert "still being read" in mail_tools.run(b, "calendar", {}) and "still being read" in mail_tools.run(b, "calendar", {})
    s.hold.set()
    end = time.monotonic() + 5
    while "Lunch" not in (out := mail_tools.run(b, "calendar", {})) and time.monotonic() < end:
        time.sleep(0.02)
    assert "Lunch" in out and len(s.asked) == 1


def test_the_command_line_tool_goes_first_and_the_service_stands_in(tmp_path):
    g = Accounts("home", events=[event("Lunch", at(hours=1))])
    g.emails = lambda: {"home": "me@x.org"}
    s = Services(row("Days", ["calendar"]), row("Days", ["calendar"], "claude", "team@x.org"),
                 Days={"items": [event("Lunch", at(hours=1)), event("Review", at(hours=2))], "error": ""})
    b = world(tmp_path, s, g)
    out = mail_tools.run(b, "calendar", {})
    assert [a[0] for a in s.asked] == ["claude"] and out.count("Lunch") == 1 and "Review" in out     # the other account's, and one event once
    g.down["home"] = "expired"
    out = mail_tools.run(b, "calendar", {})
    assert [a[0] for a in s.asked] == ["claude", "codex"] and "COULD NOT" not in out


def test_the_regular_look_spares_the_plan_and_misses_nothing(tmp_path):
    clock = [NOW]
    s = Services(row("Post", ["mail"], "claude"), Post={"items": [{"id": "1", "from": "Sam", "subject": "Hi", "date": at(hours=-1)}], "error": ""})
    m = M.MailCalendar(Accounts(), FakeStore(), lambda: clock[0], lambda t: None, s)
    assert len(m.new_mail(NOW - timedelta(hours=2)).items) == 1
    for _ in range(2):
        clock[0] += timedelta(hours=1)
        m.new_mail(clock[0] - timedelta(hours=1))
    assert len(s.asked) == 1
    clock[0] += timedelta(hours=1, minutes=1)
    m.new_mail(clock[0] - timedelta(hours=1))
    assert len(s.asked) == 2 and (NOW - timedelta(minutes=5)).astimezone().isoformat() in s.asked[1][2]       # from where the last one was


def test_a_draft_stays_here_until_the_yes_and_is_sent_once(tmp_path):
    s = Services(row("Post", ["mail"]), row("Post", ["mail"], "claude"),
                 Post={"items": [{"id": "m1", "from": "sam@x.org", "subject": "Hi", "date": at(hours=-1), "mailbox": "me@x.org"}], "error": ""})
    b = world(tmp_path, s)
    mail_tools.run(b, "check_email", {})
    out = mail_tools.run(b, "draft_email", {"reply_to_id": "m1", "body": "Yes."})
    assert "to sam@x.org, subject Re: Hi" in out and len(s.asked) == 1                    # nothing left the Mac
    did = next(iter(b.pending_drafts))
    assert mail_tools.run(b, "send_draft", {"draft_id": did}).startswith("Refused")
    b.user_turns += 1
    s.said["Post"] = {"sent": False, "error": "it says no"}
    assert "it says no" in mail_tools.run(b, "send_draft", {"draft_id": did})
    assert [a[3] for a in s.asked] == [False, True]                                        # no second way after a try to send
    mail_tools.run(b, "draft_email", {"reply_to_id": "m1", "body": "Yes."})
    assert len(b.pending_drafts) == 1                                                      # the one that failed is gone
    did, s.said["Post"] = next(iter(b.pending_drafts)), {"sent": True, "error": ""}
    b.user_turns += 1
    assert mail_tools.run(b, "send_draft", {"draft_id": did}) == "Sent." and "Subject: Re: Hi" in s.asked[-1][2] and "id m1 in the mailbox me@x.org" in s.asked[-1][2]


def test_the_text_of_a_mail_comes_from_the_service_not_from_the_model(tmp_path):
    s = Services(row("Post", ["mail"]), Post={"from": "Sam", "to": "me", "subject": "Hi", "date": "", "body": "", "call": 2, "error": "",
                                              "results": ["", "The whole text."]})
    b = world(tmp_path, s)
    assert "The whole text." in mail_tools.run(b, "read_email", {"id": "m1"})
    s.said["Post"]["call"] = 0
    assert "could not be read" in mail_tools.run(b, "read_email", {"id": "m1"})


def test_two_services_with_one_name_are_told_apart(tmp_path):
    s = Services(row("Post", ["mail"]), row("Post", ["mail"], "claude", "team@x.org"), Post={"items": [], "error": ""})
    assert [x.name for x in world(tmp_path, s).mailcal.sources("mail")] == ["Post (me@x.org)", "Post (team@x.org)"]
