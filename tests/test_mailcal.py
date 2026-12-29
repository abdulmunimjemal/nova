"""Mail and calendar over everything that is connected: a source that could not be read is never an empty one."""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit.brain import mail_tools, tools as nova_tools  # noqa: E402
from novakit.core.types import Origin, Turn
from novakit.brain.brain import Brain  # noqa: E402
from novakit.integrations import mailcal as M  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from tests.test_proactive import MON, FakeStore, Harness, at  # noqa: E402


class Accounts:
    """The gws connector with these accounts; down: {name: why}."""

    def __init__(self, *names, down=None, mail=(), events=()):
        self.names, self.down, self.mail_, self.events_, self.asked = names, dict(down or {}), list(mail), list(events), []

    def configured(self):
        return bool(self.names)

    def signed_in(self):
        return list(self.names)

    def _get(self, name, what, since):
        self.asked.append((name, since))
        if name in self.down:
            raise RuntimeError(self.down[name])
        return [dict(x) for x in what]

    def new_mail(self, name, since, query="", limit=0):
        return self._get(name, self.mail_, since)

    def events(self, name, start, end):
        return self._get(name, self.events_, start)


def brain(tmp_path, google, **more):
    b = SimpleNamespace(settings=Settings(tmp_path / "s.json"), nova=None, turn=Turn(Origin.VOICE), pending_drafts={}, user_turns=1, **more)
    b.mailcal = M.MailCalendar(google, FakeStore(), log=lambda m: None)
    return b


LUNCH = {"id": "e1", "title": "Lunch", "start": "2026-12-17T12:00:00", "end": "2026-12-17T13:00:00"}
LETTER = {"id": "m1", "from": "Sam", "subject": "Hi", "date": "2026-12-17T09:00:00"}


def test_a_calendar_that_could_not_be_read_is_never_a_free_day(tmp_path):
    out = mail_tools.run(brain(tmp_path, Accounts("default", down={"default": "not signed in"})), "calendar", {"days_ahead": 3})
    assert "COULD NOT BE READ: default: not signed in" in out and "Nothing on the calendar" not in out and "on the screen" in out
    out = mail_tools.run(brain(tmp_path, Accounts("default", down={"default": "not signed in"})), "check_email", {})
    assert "COULD NOT BE READ" in out and "No emails" not in out
    assert mail_tools.run(brain(tmp_path, Accounts("home")), "calendar", {}) == "Nothing on the calendar in that window."


def test_the_others_still_answer(tmp_path):
    g = Accounts("home", "work", down={"work": "the sign-in has expired"}, mail=[LETTER], events=[LUNCH])
    b = brain(tmp_path, g)
    for name, found in (("calendar", "[home] 2026-12-17T12:00:00"), ("check_email", "[home] id=m1")):
        out = mail_tools.run(b, name, {"account": "all"})
        assert found in out and "work: the sign-in has expired" in out and "only from home" in out
    assert "no calendar account called school, only home, work" in mail_tools.run(b, "calendar", {"account": "school"})


def test_only_what_is_connected_is_offered(tmp_path):
    def names(b):
        return {t["name"] for t in Brain.tools(b)}
    b = brain(tmp_path, Accounts("home"))
    assert set(mail_tools.NAMES) <= names(b)
    b = brain(tmp_path, Accounts())
    b.nova = SimpleNamespace(proactive=SimpleNamespace(has_connector=lambda: False))
    assert not names(b) & {*mail_tools.NAMES, "check_now", "morning_brief"} and {"see", "act", "meeting"} <= names(b)
    meeting = next(t for t in Brain.tools(b) if t["name"] == "meeting")
    assert "coming" not in meeting["input_schema"]["properties"]["action"]["enum"]
    for tool in ("check_now", "morning_brief"):                 # asked for all the same: the way on is the screen
        assert "on the screen" in nova_tools.BrainToolsMixin._run_tool(b, tool, {})


def test_mail_that_could_not_be_read_is_read_later_from_where_it_was_left():
    now = datetime(2026, 12, 17, 12, 0)
    g = Accounts("work", down={"work": "offline"}, mail=[LETTER])
    m = M.MailCalendar(g, FakeStore(), now=lambda: now, log=lambda x: None)
    first = now - timedelta(hours=1)
    assert m.new_mail(first).problems == {"work": "offline"}
    g.down.clear()
    assert [x["id"] for x in m.new_mail(now).items] == ["m1"]
    assert datetime.fromisoformat(g.asked[-1][1]).replace(tzinfo=None) == first        # not from now on
    m.new_mail(now)
    assert datetime.fromisoformat(g.asked[-1][1]).replace(tzinfo=None) == now


def test_the_brief_and_the_check_say_what_they_could_not_read():
    h = Harness(at(MON, 8, 0))
    h.p.mailcal.google = g = Accounts("home", "work", events=[{**LUNCH, "start": at(MON, 12).isoformat(), "end": at(MON, 13).isoformat()}])
    h.p._refresh_calendar(h.clock())
    g.down = {"work": "not signed in"}
    h.p.run_brief_now()
    digest = h.calls[-1][2]
    assert digest["could_not_read"] == {"mail of work": "not signed in", "calendar of work": "not signed in"}
    assert [e["account"] for e in digest["calendar_today"]] == ["home", "work"]          # as it was read last today
    assert h.p.run_check_now()["not_read"]["mail of work"] == "not signed in"
