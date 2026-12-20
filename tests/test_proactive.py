"""Offline tests for novakit/assistant/proactive.py: fake clock, fake store, fake connectors, no API calls."""
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from novakit.assistant import proactive as P  # noqa: E402

MON = datetime(2026, 12, 14)  # a Monday
SAT = datetime(2026, 12, 19)  # a Saturday


# ----------------------------------------------------------------------------- fakes

class FakeStore:
    def __init__(self):
        self.state, self.seen_set, self.notices, self.tasks = {}, set(), [], []

    def seen(self, source, item_id):
        return (source, item_id) in self.seen_set

    def mark_seen(self, source, item_id):
        self.seen_set.add((source, item_id))

    def get_state(self, key, default=None):
        return self.state.get(key, default)

    def set_state(self, key, value):
        self.state[key] = value

    def add_notice(self, kind, title, body, urgency="normal", meta=None):
        self.notices.append({"id": len(self.notices) + 1, "kind": kind, "title": title, "body": body,
                             "urgency": urgency, "meta": meta})
        return len(self.notices)

    def list_notices(self, limit=50, unread_only=False):
        return list(reversed(self.notices))[:limit]

    def mark_notice(self, nid, delivered_via=None, read=False):
        self.notices[nid - 1]["delivered_via"] = delivered_via

    def add_task(self, title, details="", status="active", source="nova", due_at=None):
        self.tasks.append({"id": len(self.tasks) + 1, "title": title, "details": details, "status": status})
        return len(self.tasks)

    def list_tasks(self, status=None):
        return [t for t in self.tasks if status is None or t["status"] == status]


class FakeGoogle:
    def __init__(self, clock):
        self.clock = clock
        self.mail = []            # list of (account, dict)
        self.events_list = []
        self.drafts, self.sent = [], []
        self.fresh_mail_each_call = False
        self.n = 0

    def accounts(self):
        return ["personal", "work"]

    def new_mail(self, account, since_iso):
        if self.fresh_mail_each_call and account == "work":
            self.n += 1
            return [{"id": f"m{self.n}", "from": "Sam <sam@x.com>", "subject": f"Mail {self.n}",
                     "snippet": "hi", "date": self.clock().isoformat(), "unread": True}]
        return [m for a, m in self.mail if a == account]

    def events(self, account, start_iso, end_iso):
        return [e for a, e in self.events_list if a == account]

    def create_draft(self, account, to, subject, body, in_reply_to=None):
        self.drafts.append({"account": account, "to": to, "subject": subject, "body": body,
                            "in_reply_to": in_reply_to})
        return {"id": f"d{len(self.drafts)}"}

    def send_draft(self, account, draft_id):  # must never be called by the engine
        self.sent.append(draft_id)
        return {}

    def status(self):
        return {"personal": "ok", "work": "ok"}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class Harness:
    def __init__(self, start, settings=None, check_out=None):
        self.clock = Clock(start)
        self.store = FakeStore()
        self.google = FakeGoogle(self.clock)
        self.settings = settings if settings is not None else {}
        self.active = True
        self.screen = True
        self.meeting = False
        self.calls = []        # (kind, time, digest)
        self.delivered = []    # notices
        self.check_out = check_out or (lambda digest: {"decision": "nothing", "reason": "", "items": []})
        self.p = P.Proactive(self.store, self.settings, {"google": self.google}, self.think, self.deliver,
                             lambda: self.active, is_screen_on=lambda: self.screen,
                             in_meeting_fn=lambda: self.meeting, now=self.clock, log_path=None)

    def think(self, kind, digest):
        self.calls.append((kind, self.clock(), digest))
        if kind == "brief":
            return {"title": "Calm Monday", "spoken": "Morning Maya. Two meetings today.",
                    "written": "Today:\n- 10:00 Standup", "suggested_tasks": []}
        return self.check_out(digest)

    def deliver(self, notice):
        self.delivered.append((self.clock(), notice))
        return notice.get("suggested_channel")

    def run(self, until, step=timedelta(minutes=1), each=None):
        while self.clock.t <= until:
            if each:
                each(self.clock.t)
            self.p.tick()
            self.clock.t += step

    def kinds(self, kind):
        return [t for k, t, _ in self.calls if k == kind]


def at(day, hh, mm=0):
    return day.replace(hour=hh, minute=mm)


# ----------------------------------------------------------------------------- brief

def test_brief_waits_for_first_use_after_brief_time():
    h = Harness(at(MON, 8, 0))

    def presence(t):
        on = t >= at(MON, 9, 10)
        h.screen = h.active = on

    h.run(at(MON, 12, 0), each=presence)
    assert h.kinds("brief") == [at(MON, 9, 10)]
    assert h.delivered[0][1]["kind"] == "brief"
    assert h.delivered[0][1]["spoken"].startswith("Morning")


def test_brief_at_brief_time_when_laptop_in_use_and_only_once():
    h = Harness(at(MON, 7, 30))
    h.run(at(MON, 21, 59))
    assert h.kinds("brief") == [at(MON, 8, 30)]


def test_brief_again_next_day():
    h = Harness(at(MON, 8, 0))
    h.run(at(MON, 9, 0))
    h.clock.t = at(MON + timedelta(days=1), 8, 0)
    h.run(at(MON + timedelta(days=1), 9, 0))
    assert h.kinds("brief") == [at(MON, 8, 30), at(MON + timedelta(days=1), 8, 30)]


def test_no_brief_when_first_use_is_in_quiet_hours():
    h = Harness(at(MON, 8, 0))

    def presence(t):
        h.screen = h.active = t >= at(MON, 22, 30)

    h.run(at(MON, 23, 30), each=presence)
    assert h.kinds("brief") == []


def test_brief_time_change_is_picked_up_live():
    settings = {"brief": {"time": "08:30"}}
    h = Harness(at(MON, 8, 0), settings=settings)
    h.run(at(MON, 8, 10))
    settings["brief"]["time"] = "08:15"   # Maya: "Nova, move my brief to 8:15"
    h.run(at(MON, 8, 40))
    assert h.kinds("brief") == [at(MON, 8, 15)]


def test_brief_waits_for_meeting_to_end():
    h = Harness(at(MON, 8, 0))

    def meeting(t):
        h.meeting = at(MON, 8, 20) <= t < at(MON, 9, 0)

    h.run(at(MON, 9, 30), each=meeting)
    assert h.kinds("brief") == [at(MON, 9, 0)]


def test_run_brief_now_counts_as_today():
    h = Harness(at(MON, 7, 45))
    n = h.p.run_brief_now(deliver=False)
    assert n["kind"] == "brief" and n["spoken"]
    assert h.delivered == []
    h.run(at(MON, 10, 0))
    assert h.kinds("brief") == [at(MON, 7, 45)]


def test_brief_failure_retries_later():
    h = Harness(at(MON, 8, 30))
    fails = {"n": 1}
    orig = h.think

    def flaky(kind, digest):
        if kind == "brief" and fails["n"]:
            fails["n"] -= 1
            raise RuntimeError("network")
        return orig(kind, digest)

    h.p.think = flaky
    h.run(at(MON, 9, 0))
    assert h.kinds("brief") == [at(MON, 8, 40)]


# ----------------------------------------------------------------------------- checks

def check_times(h):
    return h.kinds("check")


def test_cadence_switches_between_busy_and_other_hours():
    h = Harness(at(MON, 7, 0), settings={"brief": {"enabled": False}})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 21, 0))
    ts = check_times(h)
    gaps = {(a.strftime("%H:%M"), int((b - a).total_seconds() // 60)) for a, b in zip(ts, ts[1:])}
    assert ts[0] == at(MON, 7, 0)
    assert ("07:00", 120) in gaps
    busy = [g for (s, g) in gaps if "09:00" <= s < "18:30"]
    assert busy and all(g == 30 for g in busy)
    assert ts[-1] - ts[-2] == timedelta(minutes=120)


def test_weekend_is_every_two_hours():
    h = Harness(at(SAT, 9, 0), settings={"brief": {"enabled": False}})
    h.google.fresh_mail_each_call = True
    h.run(at(SAT, 17, 0))
    ts = check_times(h)
    assert all(b - a == timedelta(minutes=120) for a, b in zip(ts, ts[1:]))
    assert len(ts) == 5


def test_custom_cadence_from_settings():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False},
                                          "checks": {"busy": {"every_minutes": 10}}})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 11, 0))
    assert len(check_times(h)) == 7


def test_wake_catch_up_is_a_single_check():
    h = Harness(at(MON, 9, 0), settings={"brief": {"enabled": False}})
    h.google.fresh_mail_each_call = True

    def presence(t):
        h.screen = h.active = not (at(MON, 10, 0) <= t < at(MON, 14, 0))

    h.run(at(MON, 15, 0), each=presence)
    ts = check_times(h)
    during = [t for t in ts if at(MON, 10, 0) <= t < at(MON, 14, 0)]
    assert during == []
    after = [t for t in ts if t >= at(MON, 14, 0)]
    assert after[:2] == [at(MON, 14, 0), at(MON, 14, 30)]


def test_no_think_call_when_nothing_new_and_dedupe():
    h = Harness(at(MON, 9, 0), settings={"brief": {"enabled": False}})
    h.google.mail = [("work", {"id": "abc", "from": "Sam", "subject": "Contract", "snippet": "please sign",
                               "date": "2026-12-14T08:55:00", "unread": True})]
    h.run(at(MON, 12, 0))
    checks = h.calls
    assert len(checks) == 1                       # only the first check had something new
    assert checks[0][2]["items"][0]["id"] == "mail:work:abc"
    assert all(not k.startswith("_") for k in checks[0][2]["items"][0])
    assert ("mail:work", "abc") in h.store.seen_set
    assert h.store.state[P.K_LAST_CHECK]          # checks kept running, just no API call


def test_brief_marks_items_seen_so_checks_do_not_repeat_them():
    h = Harness(at(MON, 8, 30))
    h.google.mail = [("personal", {"id": "x1", "from": "Mum", "subject": "Dinner", "snippet": "",
                                   "date": "2026-12-14T07:00:00", "unread": True})]
    h.run(at(MON, 12, 0))
    assert [k for k, _, _ in h.calls] == ["brief"]
    assert h.calls[0][2]["unread_mail"][0]["subject"] == "Dinner"


def test_failed_check_leaves_items_for_next_check():
    state = {"fail": True}

    def out(digest):
        if state["fail"]:
            state["fail"] = False
            raise RuntimeError("api down")
        return {"decision": "nothing", "reason": "", "items": []}

    h = Harness(at(MON, 9, 0), settings={"brief": {"enabled": False}}, check_out=out)
    h.google.mail = [("work", {"id": "abc", "subject": "Q", "date": "2026-12-14T08:55:00"})]
    h.run(at(MON, 10, 0))
    assert check_times(h) == [at(MON, 9, 0), at(MON, 9, 30)]
    assert ("mail:work", "abc") in h.store.seen_set


# ----------------------------------------------------------------------------- quiet hours, meetings

def notify(title="Reply to Sam", body="He needs the contract today.", src=None):
    return {"action": "notify", "title": title, "body": body, "spoken": "", "source_ids": src or [],
            "task_details": "", "task_due": "", "reply_to_item": "", "draft_body": ""}


def urgent(title="Security alert", spoken="Someone reset your password."):
    return {**notify(title, "Password reset you did not ask for."), "action": "urgent", "spoken": spoken}


def test_quiet_hours_hold_normal_and_allow_urgent():
    h = Harness(at(MON, 22, 30), settings={"brief": {"enabled": False}},
                check_out=lambda d: {"decision": "act", "reason": "", "items": [notify(), urgent()]})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 22, 30))
    assert [n["urgency"] for _, n in h.delivered] == ["urgent"]
    assert h.delivered[0][1]["context"]["quiet_hours"] is True
    assert h.delivered[0][1]["suggested_channel"] == "notify"     # never spoken in quiet hours
    assert len(h.store.state[P.K_PENDING]) == 1                    # normal one held


def test_quiet_hours_no_checks_when_urgent_not_allowed():
    h = Harness(at(MON, 22, 0), settings={"brief": {"enabled": False},
                                          "quiet_hours": {"start": "22:00", "end": "07:00", "allow_urgent": False}})
    h.google.fresh_mail_each_call = True
    h.run(at(MON + timedelta(days=1), 7, 0))
    ts = check_times(h)
    assert ts == [at(MON + timedelta(days=1), 7, 0)]


def test_held_items_go_into_the_morning_brief():
    h = Harness(at(MON, 23, 0), check_out=lambda d: {"decision": "act", "reason": "", "items": [notify()]})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 23, 0))
    assert h.delivered == []
    h.google.fresh_mail_each_call = False
    h.clock.t = at(MON + timedelta(days=1), 8, 30)
    h.p.tick()
    brief = [d for k, _, d in h.calls if k == "brief"][0]
    assert brief["held_overnight"][0]["title"] == "Reply to Sam"
    assert h.store.state[P.K_PENDING] == []


def test_normal_notice_held_during_meeting_urgent_not():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}},
                check_out=lambda d: {"decision": "act", "reason": "", "items": [notify(), urgent()]})
    h.google.fresh_mail_each_call = True
    h.meeting = True
    h.p.tick()
    assert [n["urgency"] for _, n in h.delivered] == ["urgent"]
    assert h.delivered[0][1]["context"]["in_meeting"] is True
    assert h.delivered[0][1]["suggested_channel"] == "notify"     # never speak in a meeting
    h.meeting = False
    h.google.fresh_mail_each_call = False
    h.clock.t += timedelta(minutes=1)
    h.p.tick()
    assert [n["urgency"] for _, n in h.delivered] == ["urgent", "normal"]


def test_urgent_is_spoken_when_free():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}},
                check_out=lambda d: {"decision": "act", "reason": "", "items": [urgent()]})
    h.google.fresh_mail_each_call = True
    h.p.tick()
    assert h.delivered[0][1]["suggested_channel"] == "speak"


# ----------------------------------------------------------------------------- rate limit, batching

def test_rate_limit_and_batching():
    settings = {"brief": {"enabled": False}, "checks": {"busy": {"every_minutes": 5}},
                "interruptions": {"max_per_hour": 3, "min_gap_minutes": 0}}
    h = Harness(at(MON, 10, 0), settings=settings,
                check_out=lambda d: {"decision": "act", "reason": "", "items": [notify(f"Item {len(h.calls)}")]})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 10, 59))
    first_hour = [n for t, n in h.delivered if t < at(MON, 11, 0)]
    assert len(first_hour) == 3
    assert len(check_times(h)) == 12
    h.run(at(MON, 11, 1))
    batched = [n for t, n in h.delivered if t >= at(MON, 11, 0)]
    assert batched and batched[0]["meta"].get("batched", 0) >= 2
    assert batched[0]["title"].endswith("things for you")


def test_min_gap_between_notices():
    settings = {"brief": {"enabled": False}, "checks": {"busy": {"every_minutes": 5}},
                "interruptions": {"max_per_hour": 10, "min_gap_minutes": 15}}
    h = Harness(at(MON, 10, 0), settings=settings,
                check_out=lambda d: {"decision": "act", "reason": "", "items": [notify()]})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 10, 59))
    times = [t for t, _ in h.delivered]
    assert all(b - a >= timedelta(minutes=15) for a, b in zip(times, times[1:]))


def test_mostly_nothing_produces_no_notices():
    h = Harness(at(MON, 9, 0), settings={"brief": {"enabled": False}})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 18, 0))
    assert h.delivered == [] and h.store.notices == []


def test_run_check_now_ignores_rate_limit_and_flushes_pending():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}},
                check_out=lambda d: {"decision": "act", "reason": "", "items": [notify()]})
    h.store.state[P.K_PENDING] = [{"title": "Held one", "body": "x", "source_ids": [], "meta": {}}]
    h.meeting = True
    h.google.fresh_mail_each_call = True
    r = h.p.run_check_now()
    assert r["new_items"] == 1 and len(r["notices"]) == 1
    assert r["notices"][0]["meta"]["batched"] == 2


# ----------------------------------------------------------------------------- actions

def test_add_task_and_draft_reply_never_sends():
    def out(d):
        email = d["items"][0]["id"]
        return {"decision": "act", "reason": "Sam waits on a reply", "items": [
            {**notify(), "action": "add_task", "title": "Send Sam the signed contract",
             "task_details": "He asked today"},
            {**notify(), "action": "add_task", "title": "Send Sam the signed contract"},
            {**notify("Draft reply to Sam"), "action": "draft_reply", "reply_to_item": email,
             "draft_body": "Hi Sam, sending it this afternoon. Maya"},
        ]}

    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}}, check_out=out)
    h.google.mail = [("work", {"id": "abc", "from": "Sam <sam@x.com>", "subject": "Contract",
                               "snippet": "can you sign", "date": "2026-12-14T09:50:00", "unread": True})]
    r = h.p.run_check_now()
    assert [t["title"] for t in h.store.tasks] == ["Send Sam the signed contract"]
    assert h.google.drafts == [{"account": "work", "to": "Sam <sam@x.com>", "subject": "Re: Contract",
                                "body": "Hi Sam, sending it this afternoon. Maya", "in_reply_to": "abc"}]
    assert h.google.sent == []
    approvals = r["notices"][0]["meta"]["approvals"]
    assert approvals[0]["action"] == "send_draft" and approvals[0]["draft_id"] == "d1"


def test_draft_for_unknown_item_is_ignored():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}},
                check_out=lambda d: {"decision": "act", "reason": "", "items": [
                    {**notify(), "action": "draft_reply", "reply_to_item": "mail:work:nope", "draft_body": "x"}]})
    h.google.fresh_mail_each_call = True
    r = h.p.run_check_now()
    assert h.google.drafts == [] and r["drafts"] == []


# ----------------------------------------------------------------------------- robustness

def test_thread_survives_errors_and_stops_fast(tmp_path):
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}})
    h.google.fresh_mail_each_call = True

    def boom(kind, digest):
        raise RuntimeError("boom")

    def broken_screen():
        raise ValueError("bad")

    h.p.think = boom
    h.p.tick_seconds = 0.02
    h.p.log_path = tmp_path / "proactive.log"
    h.p.start()
    time.sleep(0.2)
    assert h.p._thread.is_alive()
    h.p._screen_on_fn = broken_screen  # even presence failures must not kill it
    time.sleep(0.1)
    assert h.p._thread.is_alive()
    t0 = time.monotonic()
    h.p.stop()
    assert time.monotonic() - t0 < 1.0
    assert not h.p._thread.is_alive()
    assert (tmp_path / "proactive.log").exists()


def test_stop_while_think_in_flight_returns_quickly():
    gate = threading.Event()

    def slow(digest):
        gate.wait(5)
        return {"decision": "act", "reason": "", "items": [notify()]}

    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}}, check_out=slow)
    h.google.fresh_mail_each_call = True
    h.p.tick_seconds = 0.02
    h.p.start()
    time.sleep(0.1)
    t0 = time.monotonic()
    h.p.stop()
    assert time.monotonic() - t0 < 1.2
    gate.set()
    time.sleep(0.1)
    assert h.delivered == []   # nothing delivered after stop()


def test_bad_think_output_is_tolerated():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}},
                check_out=lambda d: {"items": [None, {"action": "weird"}, {"action": "notify"}]})
    h.google.fresh_mail_each_call = True
    h.p.tick()
    assert len(h.delivered) == 1 and h.delivered[0][1]["title"] == "Something for you"


def test_status_for_ui():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}})
    h.p.tick()
    s = h.p.status()
    assert s["check_every_minutes"] == 30 and s["pending"] == 0 and s["quiet_hours_now"] is False


# ----------------------------------------------------------------------------- helpers

def test_read_config_shapes():
    c = P.read_config({"brief": "9:15", "quiet_hours": ["23:00", "06:30"], "rules": "no newsletters",
                       "checks": {"busy_every_minutes": 20, "other_every_minutes": 90,
                                  "busy_days": "Sun-Thu", "busy_hours": ["08:00", "17:00"]}})
    assert c.brief_time.hour == 9 and c.brief_time.minute == 15
    assert (c.quiet_start.hour, c.quiet_end.minute) == (23, 30)
    assert c.busy_every == 20 and c.other_every == 90
    assert c.busy_days == (0, 1, 2, 3, 6)
    assert c.rules == ["no newsletters"]
    d = P.read_config(None)
    assert d.busy_every == 30 and d.other_every == 120 and d.brief_time.hour == 8


def test_read_config_from_settings_object():
    class S:
        def get(self):
            return {"brief": {"time": "7:45 am"}}
    assert P.read_config(S()).brief_time.hour == 7


def test_in_window_crosses_midnight():
    c = P.read_config({})
    assert P.is_quiet(at(MON, 23, 0), c) and P.is_quiet(at(MON, 6, 59), c)
    assert not P.is_quiet(at(MON, 7, 0), c) and not P.is_quiet(at(MON, 21, 59), c)


def test_match_call_window():
    w = lambda o, t, layer=0: {"owner": o, "title": t, "layer": layer}  # noqa: E731
    assert P.match_call_window([w("zoom.us", "Zoom Meeting")])
    assert not P.match_call_window([w("zoom.us", "Zoom Workplace")])
    assert P.match_call_window([w("Google Chrome", "Meet - abc-defg-hij")])
    assert P.match_call_window([w("Arc", "Weekly sync - Google Meet")])
    assert not P.match_call_window([w("Google Chrome", "Inbox - Gmail")])
    assert P.match_call_window([w("Microsoft Teams", "Meeting with Priya | Microsoft Teams")])
    assert P.match_call_window([w("Slack", "Huddle: #eng")])
    assert P.match_call_window([w("FaceTime", "")])
    assert not P.match_call_window([w("FaceTime", "", layer=25)])
    assert not P.match_call_window([w("Slack", "general | Northwind")])


def test_in_meeting_from_store_calendar_cache():
    s = FakeStore()
    s.state[P.K_CALENDAR] = {"events": [
        {"title": "Lunch", "start": "2026-12-14T12:00:00", "end": "2026-12-14T13:00:00", "attendees": []},
        {"title": "Sync", "start": "2026-12-14T14:00:00", "end": "2026-12-14T14:30:00",
         "attendees": ["a", "b"]},
        {"title": "All day", "start": "2026-12-14", "end": "2026-12-15", "attendees": ["a", "b"]},
    ]}
    assert not P.in_meeting(s, at(MON, 12, 15), windows=[])        # solo block is not a meeting
    assert P.in_meeting(s, at(MON, 14, 10), windows=[])
    assert not P.in_meeting(s, at(MON, 14, 30), windows=[])
    assert P.in_meeting(None, at(MON, 9, 0), windows=[{"owner": "zoom.us", "title": "Zoom Meeting", "layer": 0}])


def test_meeting_from_live_calendar_via_engine():
    h = Harness(at(MON, 10, 5), settings={"brief": {"enabled": False}},
                check_out=lambda d: {"decision": "act", "reason": "", "items": [notify()]})
    h.p._in_meeting_fn = None
    h.google.events_list = [("work", {"id": "e1", "title": "Client call", "start": "2026-12-14T10:00:00",
                                      "end": "2026-12-14T11:00:00", "link": "https://meet.google.com/x"})]
    h.google.fresh_mail_each_call = True
    from novakit.assistant import proactive
    orig = proactive.list_windows
    proactive.list_windows = lambda: []
    try:
        h.p.tick()
    finally:
        proactive.list_windows = orig
    assert h.delivered == []                         # held: a meeting is happening now
    assert h.calls[0][2]["in_meeting"] is True


def test_upcoming_event_is_an_item_once():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}})
    h.google.events_list = [("work", {"id": "e1", "title": "Board call", "start": "2026-12-14T10:40:00",
                                      "end": "2026-12-14T11:00:00", "attendees": ["a", "b"]})]
    h.run(at(MON, 11, 0))
    assert len(h.calls) == 1 and h.calls[0][2]["items"][0]["type"] == "event_soon"


def test_schemas_are_strict_compatible():
    def walk(s):
        if s.get("type") == "object":
            assert s.get("additionalProperties") is False
            assert set(s["required"]) == set(s["properties"])
            for v in s["properties"].values():
                walk(v)
        if s.get("type") == "array":
            walk(s["items"])
    walk(P.CHECK_SCHEMA)
    walk(P.BRIEF_SCHEMA)


def test_no_em_dash_anywhere():
    for f in (Path(P.__file__), Path(__file__)):
        assert chr(0x2014) not in f.read_text()


def test_read_config_matches_settings_module_defaults():
    import copy
    settings = pytest.importorskip("novakit.settings")
    d = copy.deepcopy(settings.DEFAULTS)
    c = P.read_config(d)
    assert (c.brief_time.hour, c.brief_time.minute) == (8, 30) and c.brief_enabled
    assert (c.quiet_start.hour, c.quiet_end.hour) == (22, 7) and c.urgent_in_quiet
    assert (c.busy_every, c.other_every) == (30, 120)
    assert c.busy_days == (0, 1, 2, 3, 4)
    assert (c.busy_start.hour, c.busy_end.hour) == (9, 19)
    d["checks"].update(busy_every_min=45, busy_end="18:00", enabled=False)
    d["urgent_breaks_quiet_hours"] = False
    c = P.read_config(d)
    assert c.busy_every == 45 and c.busy_end.hour == 18 and not c.checks_enabled and not c.urgent_in_quiet


def test_checks_can_be_turned_off():
    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}, "checks": {"enabled": False}})
    h.google.fresh_mail_each_call = True
    h.run(at(MON, 12, 0))
    assert h.calls == []


def test_slack_and_notion_digest_since_items():
    class Slack:
        @staticmethod
        def digest_since(since_iso):
            return [{"source": "slack", "id": "C1:123.4", "kind": "dm", "from": "Priya", "text": "ping"}]

    h = Harness(at(MON, 10, 0), settings={"brief": {"enabled": False}})
    h.p.connectors = {"google": h.google, "slack": Slack}
    h.run(at(MON, 11, 0))
    assert len(h.calls) == 1
    it = h.calls[0][2]["items"][0]
    assert it["id"] == "slack:C1:123.4" and it["type"] == "slack" and it["kind"] == "dm"
